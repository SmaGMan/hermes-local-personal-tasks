"""Regression tests for weekly/interval schedules, isolated from live tasks."""
import json
import sqlite3
import unittest
from contextlib import closing
import test_task_registry as base


class RecurrenceTests(unittest.TestCase):
    setUp = base.RegistryTests.setUp
    run_cli = base.RegistryTests.run_cli
    add_task = base.RegistryTests.add_task

    def keys(self, now):
        return [r['occurrence'] for r in json.loads(self.run_cli('due', now=now).stdout)]

    def test_weekly_alignment_single_open_and_completion(self):
        tid = self.add_task('--weekly-day', '2')
        self.assertEqual(self.keys('2026-01-12T10:00:00Z'), [])
        self.assertEqual(self.keys('2026-01-27T10:00:00Z'), ['2026-01-13'])
        self.run_cli('complete', tid, '2026-01-13', now='2026-01-27T10:00:00Z')
        self.assertEqual(self.keys('2026-01-27T10:00:00Z'), [])
        self.assertEqual(self.keys('2026-02-03T10:00:00Z'), ['2026-02-03'])
        self.run_cli('complete', tid, '2026-01-14', now='2026-01-27T10:00:00Z', ok=False)
        self.run_cli('complete', tid, '2026-02-03', now='2026-01-27T10:00:00Z', ok=False)

    def test_weekly_same_day_included_and_local_timezone(self):
        self.add_task('--weekly-day', '6')
        self.assertEqual(self.keys('2026-01-10T05:59:00Z'), [])
        self.assertEqual(self.keys('2026-01-10T06:00:00Z'), ['2026-01-10'])
        self.assertEqual(self.keys('2026-01-09T23:00:00Z'), [])

    def test_interval_anchored_to_start_not_completion(self):
        tid = self.add_task('--every-days', '3', '--start', '2024-02-27')
        self.assertEqual(self.keys('2024-03-07T10:00:00Z'), ['2024-02-27'])
        self.run_cli('complete', tid, '2024-02-27', now='2024-03-07T10:00:00Z')
        self.assertEqual(self.keys('2024-03-07T10:00:00Z'), [])
        self.assertEqual(self.keys('2024-03-09T10:00:00Z'), [])
        self.assertEqual(self.keys('2024-03-10T10:00:00Z'), ['2024-03-10'])
        task = json.loads(self.run_cli('show', tid).stdout)
        self.assertEqual((task['kind'], task['every_days']), ('interval', 3))

    def test_daily_and_year_boundary(self):
        self.add_task('--every-days', '1', '--start', '2025-12-31')
        self.assertEqual(self.keys('2026-01-02T10:00:00Z'), ['2025-12-31'])

    def test_invalid_and_mutually_exclusive_modes(self):
        for flags in [('--weekly-day', '0'), ('--weekly-day', '8'), ('--every-days', '0'), ('--every-days', '-1'), ('--every-days', '1.5'), ('--weekly-day', '2', '--every-days', '7')]:
            with self.subTest(flags=flags):
                self.run_cli('add', '--title', 'bad', '--start', '2026-01-10', *flags, ok=False)
        self.run_cli('init')
        self.assertEqual(json.loads(self.run_cli('list').stdout), [])

    def test_migration_preserves_old_task_history_and_claims(self):
        tid = self.add_task('--once')
        self.run_cli('tick')
        before = json.loads(self.run_cli('history', tid).stdout)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute('ALTER TABLE tasks DROP COLUMN weekly_day')
            con.execute('ALTER TABLE tasks DROP COLUMN every_days')
        self.run_cli('init')
        self.assertEqual(json.loads(self.run_cli('history', tid).stdout), before)
        self.assertEqual(self.run_cli('tick').stdout, '')
        self.add_task('--weekly-day', '6')

    def test_new_modes_tick_dedupe_snooze_pause_archive(self):
        for mode in [('--weekly-day', '6'), ('--every-days', '7')]:
            tid = self.add_task(*mode)
            self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick').stdout)
            self.assertEqual(self.run_cli('tick').stdout, '')
            self.run_cli('snooze', tid, '2026-01-10', '--until', '2026-01-12')
            self.assertEqual(self.run_cli('tick', now='2026-01-11T10:00:00Z').stdout, '')
            self.run_cli('pause', tid)
            self.assertEqual(self.run_cli('tick', now='2026-01-17T10:00:00Z').stdout, '')
            self.run_cli('resume', tid, now='2026-01-17T10:00:00Z')
            msg = self.run_cli('tick', now='2026-01-17T10:00:00Z').stdout
            self.assertIn(f"[{int(tid[1:]):03d}]", msg)
            self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('history', tid).stdout)['occurrences']], ['2026-01-10'])
            self.run_cli('archive', tid, now='2026-01-17T10:00:00Z')

    def test_weekly_dst_keeps_local_reminder_slots(self):
        tid = json.loads(self.run_cli('add', '--title', 'DST', '--weekly-day', '7', '--start', '2026-03-29', '--timezone', 'Europe/London', '--reminder-times', '08:25,13:25,20:25').stdout)['id']
        self.assertEqual(self.run_cli('tick', now='2026-03-29T07:24:00Z').stdout, '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-03-29T07:25:00Z').stdout)
        self.assertEqual(self.run_cli('tick', now='2026-03-29T07:26:00Z').stdout, '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-03-29T12:25:00Z').stdout)
        self.run_cli('complete', tid, '2026-03-29', now='2026-03-29T12:26:00Z')
        self.assertEqual(self.run_cli('tick', now='2026-03-29T19:25:00Z').stdout, '')


if __name__ == '__main__':
    unittest.main()
