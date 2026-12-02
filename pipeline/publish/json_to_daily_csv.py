#!/usr/bin/env python3
"""
Convert a filled-in daily-quiz JSON file (see scripts/publish/new_questions/TEMPLATE.json) into
rows appended to master-data/daily_quiz.csv -- the CSV publish_daily.py actually reads.

This is the human-friendly front door: fill in JSON, this script turns it into CSV rows with
full validation, and it only ever appends -- existing rows in daily_quiz.csv are never touched,
reordered or rewritten.

Usage:
    python3 scripts/publish/json_to_daily_csv.py scripts/publish/new_questions/2026-12-02.json
"""
import csv
import json
import sys
from pathlib import Path

VALID_SUBJECTS = {'CDP', 'MATHEMATICS', 'EVS', 'HINDI', 'ENGLISH', 'SCIENCE', 'SOCIAL_SCIENCE'}
ANSWER_INDEX = {'A': 0, 'B': 1, 'C': 2, 'D': 3}
OPTION_KEYS = ['option_a', 'option_b', 'option_c', 'option_d']
REQUIRED_SIZE = 20
FIELDS = ['quiz_id', 'date', 'title', 'exam_tags', 'subject_id', 'duration_minutes', 'sequence',
          'question_id', 'question', 'option_a', 'option_b', 'option_c', 'option_d', 'answer',
          'explanation', 'status']


class FormatError(Exception):
    pass


def contains_placeholder(value) -> bool:
    return isinstance(value, str) and 'REPLACE_ME' in value


def validate_and_build_rows(data: dict, existing_ids: set) -> list:
    date = data.get('date')
    subject_id = data.get('subject_id')
    questions = data.get('questions') or []

    if contains_placeholder(date) or not date:
        raise FormatError('top-level "date" is missing or still has REPLACE_ME')
    if subject_id not in VALID_SUBJECTS:
        raise FormatError(f'"subject_id" must be one of {sorted(VALID_SUBJECTS)}, got {subject_id!r}')
    if len(questions) != REQUIRED_SIZE:
        raise FormatError(f'expected exactly {REQUIRED_SIZE} questions, found {len(questions)}')

    title = data.get('title') or 'दैनिक क्विज़'
    duration = data.get('duration_minutes') or 10
    quiz_id = f'DAILY_{date}'

    seen_in_file = set()
    rows = []
    for i, q in enumerate(questions, start=1):
        where = f'question #{i}'
        qid = q.get('question_id')
        if contains_placeholder(qid) or not qid:
            raise FormatError(f'{where}: question_id is missing or still has REPLACE_ME')
        if qid in seen_in_file:
            raise FormatError(f'{where}: duplicate question_id {qid!r} within this file')
        if qid in existing_ids:
            raise FormatError(f'{where}: question_id {qid!r} already exists in daily_quiz.csv -- '
                               f'ids must be unique forever; edit the existing row instead of reusing its id')
        seen_in_file.add(qid)

        question_text = q.get('question')
        if contains_placeholder(question_text) or not (question_text or '').strip():
            raise FormatError(f'{where} ({qid}): question text is missing or still has REPLACE_ME')

        opts = {k: q.get(k) for k in OPTION_KEYS}
        for k in ('option_a', 'option_b'):
            if contains_placeholder(opts[k]) or not (opts[k] or '').strip():
                raise FormatError(f'{where} ({qid}): {k} is missing or still has REPLACE_ME')

        answer = (q.get('answer') or '').strip().upper()
        if answer not in ANSWER_INDEX:
            raise FormatError(f'{where} ({qid}): answer {answer!r} is not one of A-D')
        idx = ANSWER_INDEX[answer]
        option_values = [opts[k] for k in OPTION_KEYS]
        if idx >= len(OPTION_KEYS) or not (option_values[idx] or '').strip() or contains_placeholder(option_values[idx]):
            raise FormatError(f'{where} ({qid}): answer {answer} does not match a filled-in option')

        explanation = q.get('explanation')
        if contains_placeholder(explanation) or not (explanation or '').strip():
            raise FormatError(f'{where} ({qid}): explanation is missing or still has REPLACE_ME')

        rows.append({
            'quiz_id': quiz_id, 'date': date, 'title': title, 'exam_tags': data.get('exam_tags', 'CTET'),
            'subject_id': subject_id, 'duration_minutes': str(duration), 'sequence': str(i),
            'question_id': qid, 'question': question_text.strip(),
            'option_a': opts['option_a'].strip(), 'option_b': opts['option_b'].strip(),
            'option_c': (opts['option_c'] or '').strip(), 'option_d': (opts['option_d'] or '').strip(),
            'answer': answer, 'explanation': explanation.strip(), 'status': 'PUBLISHED',
        })
    return rows


def load_existing_ids(csv_path: Path) -> set:
    if not csv_path.exists():
        return set()
    with csv_path.open(encoding='utf-8-sig', newline='') as f:
        return {r['question_id'] for r in csv.DictReader(f) if r.get('question_id')}


def append_rows(csv_path: Path, rows: list) -> None:
    is_new = not csv_path.exists()
    with csv_path.open('a', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if is_new:
            w.writeheader()
        for r in rows:
            w.writerow(r)


def main() -> None:
    if len(sys.argv) != 2:
        print('usage: python3 json_to_daily_csv.py <path-to-filled-in.json>', file=sys.stderr)
        raise SystemExit(1)
    json_path = Path(sys.argv[1])
    csv_path = Path('master-data/daily_quiz.csv')

    data = json.loads(json_path.read_text(encoding='utf-8'))
    existing_ids = load_existing_ids(csv_path)

    try:
        rows = validate_and_build_rows(data, existing_ids)
    except FormatError as e:
        print(f'\n✘ Not appended — fix this first:\n  {e}\n', file=sys.stderr)
        raise SystemExit(1)

    append_rows(csv_path, rows)
    print(f'✔ Appended {len(rows)} questions for {data["date"]} to {csv_path}')
    print(f'\nNext: python3 scripts/publish/publish_daily.py --date {data["date"]}')


if __name__ == '__main__':
    main()
