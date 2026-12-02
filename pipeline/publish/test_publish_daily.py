#!/usr/bin/env python3
"""
Tests for publish_daily.py, using synthetic fixture rows (never real master data) written to a
temp CSV. Run with:  python3 -m unittest scripts/publish/test_publish_daily.py -v
"""
import csv
import json
import tempfile
import unittest
from pathlib import Path

from publish_daily import (
    DEFAULT_SIZE,
    ValidationError,
    publish_date,
    publish_week,
    validate_date_set,
    rows_for_date,
)

FIELDS = ['quiz_id', 'date', 'title', 'exam_tags', 'subject_id', 'duration_minutes', 'sequence',
          'question_id', 'question', 'option_a', 'option_b', 'option_c', 'option_d', 'answer',
          'explanation', 'status']


def make_row(date: str, seq: int, qid: str, **overrides) -> dict:
    row = {
        'quiz_id': f'DAILY_{date}', 'date': date, 'title': 'दैनिक क्विज़', 'exam_tags': 'CTET',
        'subject_id': 'CDP', 'duration_minutes': '10', 'sequence': str(seq), 'question_id': qid,
        'question': f'प्रश्न {seq}?', 'option_a': 'अ', 'option_b': 'ब', 'option_c': 'स', 'option_d': 'द',
        'answer': 'A', 'explanation': f'स्पष्टीकरण {seq}', 'status': 'PUBLISHED',
    }
    row.update(overrides)
    return row


def rows_for_full_date(date: str, size: int = DEFAULT_SIZE, qid_prefix: str = '') -> list:
    prefix = qid_prefix or date
    return [make_row(date, i, f'{prefix}_Q{i:02d}') for i in range(1, size + 1)]


def write_csv(path: Path, rows: list) -> None:
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow(r)


class ValidateDateSetTests(unittest.TestCase):
    def test_happy_path_exactly_20(self):
        rows = rows_for_full_date('2026-12-01')
        published = validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})
        self.assertEqual(len(published), 20)

    def test_fails_when_not_exactly_20(self):
        rows = rows_for_full_date('2026-12-01', size=19)
        with self.assertRaisesRegex(ValidationError, 'expected exactly 20'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})

    def test_unpublished_rows_dont_count(self):
        rows = rows_for_full_date('2026-12-01', size=20)
        rows[0]['status'] = 'NEEDS_REVIEW'
        with self.assertRaisesRegex(ValidationError, 'found 19'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})

    def test_duplicate_id_within_date_rejected(self):
        rows = rows_for_full_date('2026-12-01', size=20)
        rows[1]['question_id'] = rows[0]['question_id']
        with self.assertRaisesRegex(ValidationError, 'duplicate question_id'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})

    def test_id_reused_on_a_different_date_rejected(self):
        rows = rows_for_full_date('2026-12-01', size=20)
        seen = {rows[0]['question_id']: '2026-11-30'}
        with self.assertRaisesRegex(ValidationError, 'already published on 2026-11-30'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, seen)

    def test_answer_must_match_a_non_empty_option(self):
        rows = rows_for_full_date('2026-12-01', size=20)
        rows[0]['answer'] = 'D'
        rows[0]['option_d'] = ''
        with self.assertRaisesRegex(ValidationError, 'does not match a non-empty option'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})

    def test_answer_must_be_a_to_d(self):
        rows = rows_for_full_date('2026-12-01', size=20)
        rows[0]['answer'] = 'E'
        with self.assertRaisesRegex(ValidationError, 'is not one of A-D'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})

    def test_missing_explanation_rejected(self):
        rows = rows_for_full_date('2026-12-01', size=20)
        rows[0]['explanation'] = ''
        with self.assertRaisesRegex(ValidationError, 'missing explanation'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})

    def test_empty_question_text_rejected(self):
        rows = rows_for_full_date('2026-12-01', size=20)
        rows[0]['question'] = '  '
        with self.assertRaisesRegex(ValidationError, 'empty question text'):
            validate_date_set('2026-12-01', rows, DEFAULT_SIZE, {})

    def test_no_rows_for_date_rejected(self):
        with self.assertRaisesRegex(ValidationError, 'no rows found'):
            validate_date_set('2026-12-01', [], DEFAULT_SIZE, {})


class PublishPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out_dir = Path(self.tmp.name) / 'out'

    def tearDown(self):
        self.tmp.cleanup()

    def test_publish_date_writes_json_and_manifest_entry(self):
        rows = rows_for_full_date('2026-12-01')
        manifest = {'contentVersion': '', 'daily': [], 'weekly': []}
        daily_json = publish_date(rows, '2026-12-01', self.out_dir, DEFAULT_SIZE, {}, manifest)
        self.assertEqual(len(daily_json['questions']), 20)
        on_disk = json.loads((self.out_dir / 'daily/2026-12-01.json').read_text(encoding='utf-8'))
        self.assertEqual(on_disk['date'], '2026-12-01')
        self.assertEqual(len(manifest['daily']), 1)
        self.assertEqual(manifest['daily'][0]['date'], '2026-12-01')
        self.assertTrue(manifest['daily'][0]['version'])

    def test_republishing_identical_content_keeps_same_version(self):
        rows = rows_for_full_date('2026-12-01')
        manifest = {'contentVersion': '', 'daily': [], 'weekly': []}
        publish_date(rows, '2026-12-01', self.out_dir, DEFAULT_SIZE, {}, manifest)
        v1 = manifest['daily'][0]['version']
        publish_date(rows, '2026-12-01', self.out_dir, DEFAULT_SIZE, {}, manifest)
        self.assertEqual(len(manifest['daily']), 1)  # upserted, not duplicated
        self.assertEqual(manifest['daily'][0]['version'], v1)

    def test_correcting_a_question_changes_the_version(self):
        rows = rows_for_full_date('2026-12-01')
        manifest = {'contentVersion': '', 'daily': [], 'weekly': []}
        publish_date(rows, '2026-12-01', self.out_dir, DEFAULT_SIZE, {}, manifest)
        v1 = manifest['daily'][0]['version']
        rows[0]['explanation'] = 'सुधारा हुआ स्पष्टीकरण'
        publish_date(rows, '2026-12-01', self.out_dir, DEFAULT_SIZE, {}, manifest)
        self.assertNotEqual(manifest['daily'][0]['version'], v1)

    def test_publish_week_references_seven_dates_not_duplicated_questions(self):
        dates = [f'2026-12-{d:02d}' for d in range(7, 14)]  # Mon 2026-12-07 .. Sun 2026-12-13
        rows = []
        for d in dates:
            rows += rows_for_full_date(d, qid_prefix=d)
        manifest = {'contentVersion': '', 'daily': [], 'weekly': []}
        publish_week(rows, '2026-W50', self.out_dir, DEFAULT_SIZE, manifest)
        weekly = json.loads((self.out_dir / 'weekly/2026-W50.json').read_text(encoding='utf-8'))
        self.assertEqual(weekly['dates'], dates)
        self.assertNotIn('questions', weekly)  # reference only, no duplicated copy
        self.assertEqual(len(manifest['daily']), 7)
        self.assertEqual(len(manifest['weekly']), 1)

    def test_publish_week_fails_loudly_if_a_day_is_incomplete(self):
        dates = [f'2026-12-{d:02d}' for d in range(7, 14)]
        rows = []
        for d in dates:
            size = 19 if d == dates[3] else DEFAULT_SIZE
            rows += rows_for_full_date(d, size=size, qid_prefix=d)
        manifest = {'contentVersion': '', 'daily': [], 'weekly': []}
        with self.assertRaisesRegex(ValidationError, 'expected exactly 20'):
            publish_week(rows, '2026-W50', self.out_dir, DEFAULT_SIZE, manifest)


if __name__ == '__main__':
    unittest.main()
