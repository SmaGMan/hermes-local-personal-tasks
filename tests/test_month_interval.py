"""General calendar recurrence every N months; isolated SQLite and real CLI."""
import json
import os
from pathlib import Path

from skill_paths import SKILL_ROOT
import subprocess
import sys
import tempfile
import unittest

ENGINE = os.environ.get('TASK_REGISTRY_SCRIPT', str(SKILL_ROOT / 'scripts/task_registry.py'))


class MonthIntervalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='month-interval-')
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'tasks.sqlite3'

    def cli(self, *args, now='2027-01-05T12:00:00Z', ok=True):
        proc = subprocess.run(
            [sys.executable, ENGINE, '--db', str(self.db), '--now', now, *args],
            capture_output=True, text=True, timeout=20,
        )
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        else:
            self.assertNotEqual(proc.returncode, 0, proc.stdout)
        return proc.stdout.strip()

    def add(self, months='3', start='2027-01-05'):
        return json.loads(self.cli(
            'add', '--title', 'Temporary test only', '--start', start,
            '--every-months', months, '--timezone', 'UTC', '--reminder-time', '00:00',
        ))

    def due(self, now):
        return json.loads(self.cli('due', now=now))

    def test_month_interval_persists_distinct_mode_and_starts_on_start_date(self):
        task = self.add()
        self.assertEqual((task['kind'], task['every_days'], task['monthly_day']), ('month_interval', 3, 5))
        self.assertEqual(self.due('2027-01-04T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-01-05T00:00:00Z')], ['2027-01-05'])

    def test_n_months_are_calendar_anchored_and_late_completion_skips_elapsed_dates(self):
        task = self.add()
        task_id = task['id']
        self.cli('complete', task_id, '2027-01-05', now='2027-01-20T12:00:00Z')
        self.assertEqual(self.due('2027-04-04T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-04-05T00:00:00Z')], ['2027-04-05'])
        self.cli('complete', task_id, now='2027-05-10T12:00:00Z')
        self.assertEqual(self.due('2027-07-04T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-07-05T00:00:00Z')], ['2027-07-05'])
        self.cli('complete', task_id, '2027-07-05', now='2027-07-05T12:00:00Z')
        self.assertEqual(self.due('2027-10-04T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-10-05T00:00:00Z')], ['2027-10-05'])

    def test_short_month_clamps_then_restores_original_day_31(self):
        task = self.add(start='2027-01-31')
        task_id = task['id']
        self.cli('complete', task_id, now='2027-01-31T12:00:00Z')
        self.assertEqual(self.due('2027-04-29T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-04-30T00:00:00Z')], ['2027-04-30'])
        self.cli('complete', task_id, now='2027-05-10T12:00:00Z')
        self.assertEqual(self.due('2027-07-30T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-07-31T00:00:00Z')], ['2027-07-31'])

    def test_monthly_step_clamps_in_leap_february_and_restores_anchor(self):
        task = self.add(months='1', start='2028-01-31')
        task_id = task['id']
        self.cli('complete', task_id, now='2028-01-31T12:00:00Z')
        self.assertEqual(self.due('2028-02-28T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2028-02-29T00:00:00Z')], ['2028-02-29'])
        self.cli('complete', task_id, now='2028-02-29T12:00:00Z')
        self.assertEqual([row['occurrence'] for row in self.due('2028-03-31T00:00:00Z')], ['2028-03-31'])

    def test_invalid_month_intervals_and_conflicting_modes_do_not_add_tasks(self):
        self.add()
        for value in ('0', '-1', '1.5', 'abc', '120000'):
            self.cli('add', '--title', 'Invalid', '--start', '2027-01-05', '--every-months', value, ok=False)
        for other_mode in (('--once',), ('--monthly-day', '5'), ('--weekly-day', '1'), ('--every-days', '3'), ('--after-completion-days', '3')):
            self.cli('add', '--title', 'Conflicting', '--start', '2027-01-05', '--every-months', '3', *other_mode, ok=False)
        tasks = json.loads(self.cli('list'))
        self.assertEqual(len(tasks), 1)

    def test_due_is_read_only_and_overdue_series_keeps_one_pending_occurrence(self):
        task = self.add()
        task_id = task['id']
        before = self.db.read_bytes()
        self.assertEqual([row['occurrence'] for row in self.due('2027-05-05T12:00:00Z')], ['2027-01-05'])
        self.assertEqual(before, self.db.read_bytes())
        self.cli('tick', now='2027-05-05T12:00:00Z')
        history = json.loads(self.cli('history', task_id))
        self.assertEqual([row['occurrence'] for row in history['occurrences']], ['2027-01-05'])
        self.assertEqual([row['status'] for row in history['occurrences']], ['pending'])
        self.cli('complete', task_id, '2027-01-05', now='2027-05-05T12:00:00Z')
        self.assertEqual(self.due('2027-07-04T23:59:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-07-05T00:00:00Z')], ['2027-07-05'])

    def test_explicit_and_current_completion_are_idempotent_across_occurrences(self):
        task = self.add()
        task_id = task['id']
        first = json.loads(self.cli('complete', task_id, '2027-01-05', now='2027-01-20T12:00:00Z'))
        self.assertEqual(first['occurrence'], '2027-01-05')
        second_now = '2027-04-05T12:00:00Z'
        before_invalid = self.db.read_bytes()
        self.cli('complete', task_id, '2027-07-05', now=second_now, ok=False)
        self.assertEqual(self.db.read_bytes(), before_invalid)
        self.assertEqual(json.loads(self.cli('complete', task_id, '2027-01-05', now=second_now)), first)
        self.assertEqual([row['occurrence'] for row in self.due(second_now)], ['2027-04-05'])
        second = json.loads(self.cli('complete', task_id, now=second_now))
        self.assertEqual(second['occurrence'], '2027-04-05')
        self.assertEqual(json.loads(self.cli('complete', task_id, now='2027-04-05T13:00:00Z')), second)
        history = json.loads(self.cli('history', task_id))
        self.assertEqual(len(history['occurrences']), 2)
        self.assertEqual(len([event for event in history['events'] if event['action'] == 'complete']), 2)

    def test_snooze_and_stop_keep_series_semantics(self):
        task = self.add()
        task_id = task['id']
        self.cli('snooze', task_id, '2027-01-05', '--until', '2027-01-10', now='2027-01-05T12:00:00Z')
        self.assertEqual(self.due('2027-01-09T12:00:00Z'), [])
        self.assertEqual([row['occurrence'] for row in self.due('2027-01-10T12:00:00Z')], ['2027-01-05'])
        self.cli('complete', task_id, now='2027-01-10T12:00:00Z')
        self.cli('stop', task_id, now='2027-01-11T12:00:00Z')
        before = json.loads(self.cli('history', task_id))
        self.cli('stop', task_id, now='2027-01-12T12:00:00Z')
        self.cli('resume', task_id, now='2027-01-12T12:00:00Z', ok=False)
        self.assertEqual(self.cli('tick', now='2027-04-05T12:00:00Z'), '')
        self.assertEqual(json.loads(self.cli('history', task_id))['occurrences'], before['occurrences'])


if __name__ == '__main__':
    unittest.main()
