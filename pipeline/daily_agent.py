#!/usr/bin/env python3
"""
Helper for the daily scheduled agent (Hindi-medium app, stet-hindi-app). Keeps the mechanical parts (date, rotation, CSV format,
IDs) deterministic so the agent only has to write the questions themselves.

    python3 pipeline/daily_agent.py status   [--date YYYY-MM-DD]   # done / partial / todo for that date
    python3 pipeline/daily_agent.py topics   [--date YYYY-MM-DD]   # today's 5 subtopics (rotation slot)
    python3 pipeline/daily_agent.py previous [--date YYYY-MM-DD]   # questions from earlier days on the same slot
    python3 pipeline/daily_agent.py append questions.json [--date YYYY-MM-DD] [--replace]
    python3 pipeline/daily_agent.py week     [--date YYYY-MM-DD]   # ISO week + whether all 7 days are done

Date defaults to today in Asia/Kolkata.

Rotation: taxonomy.csv rows in file order, EXCLUDING subjects in ROTATION_EXCLUDE (this is the
Hindi-medium app, so the ENGLISH language paper is not rotated here), numbered 0..N-1. Slots per
cycle = ceil(N / 5). Day slot n = (date - 2026-12-01).days mod slots covers indices [5n .. 5n+4] mod N.

STRICT HINDI MEDIUM: `append` refuses any question, option or explanation that is not written in
Hindi (Devanagari) — see hindi_problems(). A bracketed English term such as "(ZPD)" is fine.

questions.json for `append` is a JSON list of exactly 20 objects, in order, each:
    {"subject_id": "CDP", "question": "...", "options": ["...","...","...","..."],
     "answer": "B", "explanation": "..."}
"""
import argparse, csv, io, json, os, re, sys
from datetime import date as date_cls, datetime
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
QUIZ_CSV = os.path.join(HERE, 'daily_quiz.csv')
TAXONOMY_CSV = os.path.join(HERE, 'taxonomy.csv')
EPOCH = date_cls(2026, 12, 1)
PER_DAY, QUIZ_SIZE = 5, 20
COLUMNS = ['quiz_id', 'date', 'title', 'exam_tags', 'subject_id', 'duration_minutes', 'sequence',
           'question_id', 'question', 'option_a', 'option_b', 'option_c', 'option_d', 'answer',
           'explanation', 'status']
ROTATION_EXCLUDE = {'ENGLISH'}   # Hindi-medium app: never rotate the English language paper
DEFAULTS = {'title': 'दैनिक शिक्षक पात्रता क्विज़', 'exam_tags': 'CTET', 'duration_minutes': '10',
            'status': 'PUBLISHED'}


def today_ist():
    return datetime.now(ZoneInfo('Asia/Kolkata')).date().isoformat()


def load_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def taxonomy():
    return [t for t in load_csv(TAXONOMY_CSV) if t['subject_id'] not in ROTATION_EXCLUDE]


_DEV = re.compile('[\u0900-\u097F]')
_LAT = re.compile('[A-Za-z]')


def hindi_problems(text, kind):
    """Strict Hindi-medium check. Returns a problem string, or '' if the text is acceptable.
    question/explanation: must contain Devanagari, and Latin letters may be at most 25% of all letters
    (room for a bracketed English term like "(ZPD)"). option: may be pure numbers/symbols or a short
    formula/abbreviation, but not English words."""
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
        return f'{kind} is mostly English ({100 * lat // (dev + lat)}% Latin letters)'
    return ''


def slots():
    return -(-len(taxonomy()) // PER_DAY)


def slot_for(d):
    return (date_cls.fromisoformat(d) - EPOCH).days % slots()


def topics_for(d):
    tax = taxonomy()
    n = slot_for(d)
    return n, [tax[(PER_DAY * n + i) % len(tax)] for i in range(PER_DAY)]


def rows_for(d):
    return [r for r in load_csv(QUIZ_CSV) if r['date'] == d]


def cmd_status(a):
    rows = [r for r in rows_for(a.date) if (r.get('status') or '').upper() == 'PUBLISHED']
    state = 'done' if len(rows) == QUIZ_SIZE else ('partial' if rows else 'todo')
    print(f'{a.date}: {state} ({len(rows)}/{QUIZ_SIZE} PUBLISHED rows)')


def cmd_topics(a):
    n, ts = topics_for(a.date)
    print(f'{a.date}: rotation slot {n} — write 4 questions for each, in this order')
    for i, t in enumerate(ts):
        print(f"  {i + 1}. Q{4 * i + 1:02d}-Q{4 * i + 4:02d}  subject_id={t['subject_id']:<15} "
              f"{t['subject']} ({t['subject_hi']}) > {t['topic_hi']} > {t['subtopic']}"
              + (f" / {t['subtopic_hi']}" if t['subtopic_hi'] != t['subtopic'] else '')
              + f"  [{t['paper_ids']}]"
              + (f"  (aliases: {t['aliases']})" if t.get('aliases') else ''))


def cmd_previous(a):
    n = slot_for(a.date)
    rows = load_csv(QUIZ_CSV)
    prev = [r for r in rows if r['date'] < a.date and r['date'] >= EPOCH.isoformat() and slot_for(r['date']) == n]
    if not prev:
        print(f'No earlier days on rotation slot {n} yet — nothing to avoid duplicating.')
        return
    print(f'Earlier questions on rotation slot {n} (do not repeat these):')
    for r in prev:
        print(f"  [{r['date']} {r['subject_id']}] {r['question']}")


def cmd_append(a):
    d = a.date
    qs = json.load(open(a.file, encoding='utf-8'))
    errs = []
    if not isinstance(qs, list) or len(qs) != QUIZ_SIZE:
        sys.exit(f'append: expected a JSON list of exactly {QUIZ_SIZE} questions')
    valid_subjects = {t['subject_id'] for t in taxonomy()}
    _, todays = topics_for(d)
    seen_q = set()
    for i, q in enumerate(qs, 1):
        opts = q.get('options') or []
        if q.get('subject_id') not in valid_subjects:
            errs.append(f'Q{i:02d}: subject_id {q.get("subject_id")!r} not allowed in the Hindi-medium rotation')
        elif q.get('subject_id') != todays[(i - 1) // 4]['subject_id']:
            errs.append(f'Q{i:02d}: subject_id {q.get("subject_id")!r} but `topics` says '
                        f'{todays[(i - 1) // 4]["subject_id"]!r} for this position')
        for kind, text in [('question', q.get('question') or ''), ('explanation', q.get('explanation') or '')] + \
                          [('option', str(o)) for o in opts]:
            p = hindi_problems(text, kind)
            if p:
                errs.append(f'Q{i:02d}: {p} — this is the Hindi-medium app: {text[:60]!r}')
        if not (q.get('question') or '').strip():
            errs.append(f'Q{i:02d}: empty question')
        if len(opts) != 4 or any(not str(o).strip() for o in opts):
            errs.append(f'Q{i:02d}: need exactly 4 non-empty options')
        elif len({str(o).strip().lower() for o in opts}) != 4:
            errs.append(f'Q{i:02d}: options are not distinct')
        if str(q.get('answer', '')).upper() not in 'ABCD' or len(str(q.get('answer', ''))) != 1:
            errs.append(f'Q{i:02d}: answer must be A/B/C/D')
        if not (q.get('explanation') or '').strip():
            errs.append(f'Q{i:02d}: missing explanation')
        key = (q.get('question') or '').strip().lower()
        if key in seen_q:
            errs.append(f'Q{i:02d}: same question text appears twice today')
        seen_q.add(key)
    if errs:
        sys.exit('append: refusing to write —\n  ' + '\n  '.join(errs))

    raw = open(QUIZ_CSV, 'rb').read()
    bom = raw.startswith(b'\xef\xbb\xbf')
    text = raw.decode('utf-8-sig')
    eol = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(True)
    header, body = lines[0], lines[1:]
    existing = [r for r in csv.DictReader(io.StringIO(text)) if r['date'] == d]
    if existing and not a.replace:
        sys.exit(f'append: {d} already has {len(existing)} row(s). '
                 f'Use --replace to drop them and write the new 20 (only if they are an incomplete/broken run).')
    prefix = f'DAILY_{d.replace("-", "_")}'
    if existing:
        body = [l for l in body if not l.startswith(prefix + ',')]
    if body and not body[-1].endswith(('\n', '\r')):
        body[-1] += eol

    all_ids = {r['question_id'] for r in csv.DictReader(io.StringIO(''.join([header] + body)))}
    out = io.StringIO()
    w = csv.writer(out, lineterminator=eol)
    for i, q in enumerate(qs, 1):
        qid = f'{prefix}_Q{i:02d}'
        if qid in all_ids:
            sys.exit(f'append: question_id {qid} already exists elsewhere in the file')
        w.writerow([prefix, d, DEFAULTS['title'], DEFAULTS['exam_tags'], q['subject_id'],
                    DEFAULTS['duration_minutes'], i, qid, q['question'].strip(),
                    *[str(o).strip() for o in q['options']], q['answer'].upper(),
                    q['explanation'].strip(), DEFAULTS['status']])
    new = (''.join([header] + body) + out.getvalue()).encode('utf-8')
    open(QUIZ_CSV, 'wb').write((b'\xef\xbb\xbf' if bom else b'') + new)
    print(f'append: wrote {QUIZ_SIZE} rows for {d}' + (f' (replaced {len(existing)} old rows)' if existing else ''))


def cmd_week(a):
    d = date_cls.fromisoformat(a.date)
    y, w, _ = d.isocalendar()
    days = [date_cls.fromisocalendar(y, w, i).isoformat() for i in range(1, 8)]
    rows = load_csv(QUIZ_CSV)
    counts = {x: sum(1 for r in rows if r['date'] == x and (r.get('status') or '').upper() == 'PUBLISHED') for x in days}
    complete = all(c == QUIZ_SIZE for c in counts.values())
    print(f"{y}-W{w:02d}: {'complete' if complete else 'incomplete'} — " + ', '.join(f'{k}:{v}' for k, v in counts.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('status', 'topics', 'previous', 'week'):
        p = sub.add_parser(name)
        p.add_argument('--date', default=today_ist())
    p = sub.add_parser('append')
    p.add_argument('file')
    p.add_argument('--date', default=today_ist())
    p.add_argument('--replace', action='store_true')
    a = ap.parse_args()
    date_cls.fromisoformat(a.date)
    {'status': cmd_status, 'topics': cmd_topics, 'previous': cmd_previous, 'append': cmd_append, 'week': cmd_week}[a.cmd](a)


if __name__ == '__main__':
    main()
