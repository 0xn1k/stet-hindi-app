#!/usr/bin/env python3
"""
Publish daily/weekly quiz content to a static JSON content feed for GitHub Pages.

Source: master-data/daily_quiz.csv (the same per-date question CSV build-content.js already
reads for the bundled fallback — this script is the "remote" counterpart of that bundling step).

Output: a folder that mirrors the public content-feed repo layout exactly, e.g.:
    content-feed-dist/
      manifest.json
      daily/2026-12-01.json
      weekly/2026-W49.json

This script never touches the public content repo directly — it only writes to --out
locally. Copy/commit/push that folder into your `ctet-content-feed` clone yourself (or wire
a later step to do it). That keeps "generate the files" and "publish them" as separate,
reviewable steps.

Usage:
    python3 scripts/publish/publish_daily.py --date 2026-12-01
    python3 scripts/publish/publish_daily.py --week 2026-W49
"""
import argparse
import csv
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

DEFAULT_SIZE = 20
OPTION_COLS = ['option_a', 'option_b', 'option_c', 'option_d']
ANSWER_INDEX = {'A': 0, 'B': 1, 'C': 2, 'D': 3}


class ValidationError(Exception):
    pass


_DEV = re.compile('[\u0900-\u097F]')
_LAT = re.compile('[A-Za-z]')


def hindi_problem(text: str, kind: str) -> str:
    """STRICT HINDI MEDIUM (stet-hindi-app): same rule as pipeline/daily_agent.py hindi_problems()."""
    text = re.sub(r'\([^()\u0900-\u097F]*\)', ' ', text)   # bracketed English term, e.g. (ZPD), is allowed
    dev, lat = len(_DEV.findall(text)), len(_LAT.findall(text))
    if kind == 'option':
        if dev == 0 and len(re.findall('[A-Za-z]{3,}', text)) >= 2:
            return 'option is in English, not Hindi'
        if dev and lat > dev:
            return 'option is mostly English'
        return ''
    if dev == 0:
        return f'{kind} is not in Hindi (no Devanagari text)'
    if lat > 0.25 * (dev + lat):
        return f'{kind} is mostly English'
    return ''


def read_rows(csv_path: Path) -> list:
    with csv_path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def rows_for_date(rows: list, date: str) -> list:
    return [r for r in rows if (r.get('date') or '').strip() == date]


def validate_date_set(date: str, rows: list, size: int, seen_ids: dict) -> list:
    """Runs every check from the publishing checklist (§6) and raises on the first failure."""
    if not rows:
        raise ValidationError(f'{date}: no rows found in daily_quiz.csv')
    published = [r for r in rows if (r.get('status') or 'PUBLISHED').strip().upper() == 'PUBLISHED']
    if len(published) != size:
        raise ValidationError(f'{date}: expected exactly {size} PUBLISHED questions, found {len(published)} '
                               f'(of {len(rows)} total rows for this date) — mark questions reviewed/approved first')

    ids_in_set = set()
    for r in published:
        qid = (r.get('question_id') or '').strip()
        if not qid:
            raise ValidationError(f'{date}: a row is missing question_id')
        if qid in ids_in_set:
            raise ValidationError(f'{date}: duplicate question_id {qid!r} within this date')
        ids_in_set.add(qid)
        if qid in seen_ids and seen_ids[qid] != date:
            raise ValidationError(f'{date}: question_id {qid!r} was already published on {seen_ids[qid]} — '
                                   f'ids must be unique and stable, never reused for a different question')
        seen_ids[qid] = date

        if not (r.get('question') or '').strip():
            raise ValidationError(f'{date}/{qid}: empty question text')
        opts = [(r.get(c) or '').strip() for c in OPTION_COLS]
        for kind, text in [('question', r.get('question') or ''), ('explanation', r.get('explanation') or '')] + \
                          [('option', o) for o in opts if o]:
            p = hindi_problem(text, kind)
            if p:
                raise ValidationError(f'{date}/{qid}: {p} — this is the Hindi-medium app, every question, '
                                      f'option and explanation must be in Hindi: {text[:60]!r}')
        if not opts[0] or not opts[1]:
            raise ValidationError(f'{date}/{qid}: option_a/option_b must not be empty')
        answer = (r.get('answer') or '').strip().upper()
        if answer not in ANSWER_INDEX:
            raise ValidationError(f'{date}/{qid}: answer {answer!r} is not one of A-D')
        idx = ANSWER_INDEX[answer]
        if idx >= len(opts) or not opts[idx]:
            raise ValidationError(f'{date}/{qid}: answer {answer} does not match a non-empty option')
        if not (r.get('explanation') or '').strip():
            raise ValidationError(f'{date}/{qid}: missing explanation')
    return published


def build_daily_json(date: str, published: list) -> dict:
    first = published[0]
    questions = []
    for r in sorted(published, key=lambda r: int(r.get('sequence') or 0)):
        opts = [(r.get(c) or '').strip() for c in OPTION_COLS if (r.get(c) or '').strip()]
        answer_idx = ANSWER_INDEX[r['answer'].strip().upper()]
        questions.append({
            'id': r['question_id'].strip(),
            'q': r['question'].strip(),
            'o': opts,
            'a': answer_idx,
            'e': (r.get('explanation') or '').strip(),
        })
    return {
        'quiz_id': first.get('quiz_id') or f'DAILY_{date.replace("-", "_")}',
        'date': date,
        'title': first.get('title') or 'दैनिक क्विज़',
        'subject_id': first.get('subject_id') or '',
        'duration_minutes': int(first.get('duration_minutes') or 10),
        'questions': questions,
    }


def content_hash(obj) -> str:
    blob = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(blob).hexdigest()[:12]


def iso_week_dates(week: str) -> list:
    """'2026-W49' -> the 7 ISO dates (Mon..Sun) of that week."""
    year, wk = week.split('-W')
    monday = datetime.date.fromisocalendar(int(year), int(wk), 1)
    return [(monday + datetime.timedelta(days=i)).isoformat() for i in range(7)]


def load_manifest(out_dir: Path) -> dict:
    p = out_dir / 'manifest.json'
    if p.exists():
        return json.loads(p.read_text(encoding='utf-8'))
    return {'contentVersion': '', 'daily': [], 'weekly': []}


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def upsert_manifest_entry(entries: list, key: str, key_value: str, file_rel: str, version: str) -> None:
    for e in entries:
        if e.get(key) == key_value:
            e['file'] = file_rel
            e['version'] = version
            return
    entries.append({key: key_value, 'file': file_rel, 'version': version})


def publish_date(csv_rows: list, date: str, out_dir: Path, size: int, seen_ids: dict, manifest: dict) -> dict:
    rows = rows_for_date(csv_rows, date)
    published = validate_date_set(date, rows, size, seen_ids)
    daily_json = build_daily_json(date, published)
    version = content_hash(daily_json)
    rel = f'daily/{date}.json'
    save_json(out_dir / rel, daily_json)
    upsert_manifest_entry(manifest['daily'], 'date', date, rel, version)
    print(f'  ✔ daily/{date}.json  ({len(published)} questions, v{version})')
    return daily_json


def publish_week(csv_rows: list, week: str, out_dir: Path, size: int, manifest: dict) -> None:
    dates = iso_week_dates(week)
    seen_ids: dict = {}
    daily_jsons = [publish_date(csv_rows, d, out_dir, size, seen_ids, manifest) for d in dates]
    total_qs = sum(len(dj['questions']) for dj in daily_jsons)
    if total_qs != size * 7:
        raise ValidationError(f'{week}: expected {size * 7} total questions across 7 days, got {total_qs}')
    # Reference, don't duplicate: the weekly file only points at the 7 daily dates.
    weekly_json = {'week': week, 'dates': dates}
    rel = f'weekly/{week}.json'
    version = content_hash(weekly_json)
    save_json(out_dir / rel, weekly_json)
    upsert_manifest_entry(manifest['weekly'], 'week', week, rel, version)
    print(f'  ✔ weekly/{week}.json  ({total_qs} questions across {len(dates)} days, v{version})')


def run(args) -> None:
    csv_path = Path(args.master_csv)
    if not csv_path.exists():
        raise SystemExit(f'error: {csv_path} not found')
    rows = read_rows(csv_path)
    out_dir = Path(args.out)
    manifest = load_manifest(out_dir)

    try:
        if args.date:
            publish_date(rows, args.date, out_dir, args.size, {}, manifest)
        if args.week:
            publish_week(rows, args.week, out_dir, args.size, manifest)
    except ValidationError as e:
        print(f'\n✘ Publishing stopped — validation failed:\n  {e}\n', file=sys.stderr)
        raise SystemExit(1)

    manifest['contentVersion'] = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    manifest['daily'].sort(key=lambda e: e['date'])
    manifest['weekly'].sort(key=lambda e: e['week'])
    save_json(out_dir / 'manifest.json', manifest)
    print(f'\n✔ manifest.json updated → {out_dir / "manifest.json"}')
    print('\nNext: copy/merge this folder into your ctet-content-feed clone, then:')
    print('  git add . && git commit -m "Publish content" && git push')


def main() -> None:
    ap = argparse.ArgumentParser(description='Publish daily/weekly quiz JSON to a static content-feed folder (for GitHub Pages).')
    ap.add_argument('--app', default='ctet-hindi',
                     help='App id, for your own bookkeeping (kept for forward-compat once this script is shared across apps).')
    ap.add_argument('--date', help='Publish a single date, e.g. 2026-12-01')
    ap.add_argument('--week', help='Publish a full ISO week (7 dates) and its weekly index, e.g. 2026-W49')
    ap.add_argument('--size', type=int, default=DEFAULT_SIZE, help=f'Required questions per day (default {DEFAULT_SIZE})')
    ap.add_argument('--master-csv', default='master-data/daily_quiz.csv', help='Source CSV with per-date question rows')
    ap.add_argument('--out', default='content-feed-dist', help='Output folder mirroring the public content repo')
    args = ap.parse_args()
    if not args.date and not args.week:
        ap.error('pass --date YYYY-MM-DD or --week YYYY-Www')
    run(args)


if __name__ == '__main__':
    main()
