"""Single-open semantics; subprocesses and databases isolated in temporary dirs."""
import json
import sqlite3
import unittest
from contextlib import closing
import test_task_registry as base

class SingleOpenTests(unittest.TestCase):
    setUp = base.RegistryTests.setUp
    run_cli = base.RegistryTests.run_cli
    add_task = base.RegistryTests.add_task

    def test_only_earliest_occurrence_exists(self):
        tid = self.add_task('--monthly-day', '10')
        now = '2026-04-11T10:00:00Z'
        rows = json.loads(self.run_cli('due', now=now).stdout)
        self.assertEqual([r['occurrence'] for r in rows], ['2026-01-10'])
        self.run_cli('tick', now=now)
        hist = json.loads(self.run_cli('history', tid).stdout)
        self.assertEqual([r['occurrence'] for r in hist['occurrences']], ['2026-01-10'])

    def test_short_completion_before_reminder_skips_elapsed_calendar_dates(self):
        tid = self.add_task('--monthly-day', '10')
        when = '2026-04-10T01:00:00Z'
        first = json.loads(self.run_cli('complete', tid, now=when).stdout)
        self.assertEqual(first['occurrence'], '2026-01-10')
        self.assertEqual(json.loads(self.run_cli('complete', tid, now=when).stdout), first)
        self.assertEqual(json.loads(self.run_cli('due', now='2026-04-11T10:00:00Z').stdout), [])
        self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('due', now='2026-05-10T10:00:00Z').stdout)], ['2026-05-10'])
        hist = json.loads(self.run_cli('history', tid).stdout)
        self.assertEqual(len(hist['events']), 1)
        self.assertEqual(len(hist['occurrences']), 1)

    def test_suppressed_explicit_date_rejected_without_changes(self):
        tid = self.add_task('--monthly-day', '10')
        before = self.db.read_bytes()
        self.run_cli('complete', tid, '2026-02-10', now='2026-04-11T10:00:00Z', ok=False)
        self.assertEqual(self.db.read_bytes(), before)
        self.run_cli('complete', tid, now='2026-01-09T10:00:00Z', ok=False)
        self.assertEqual(self.db.read_bytes(), before)

    def test_legacy_reconciliation_preserves_audit_and_blocks_dormant_backlog(self):
        tid = self.add_task('--monthly-day', '10')
        with closing(sqlite3.connect(self.db)) as con, con:
            for key in ['2026-01-10', '2026-02-10', '2026-03-10', '2026-12-10']:
                con.execute('INSERT INTO occurrences(task_id,occurrence) VALUES (?,?)', (tid, key))
            con.execute('INSERT INTO reminder_claims VALUES (?,?,?,?)', (tid, '2026-02-10', '2026-02-11', 'saved'))
        now = '2026-04-11T10:00:00Z'
        before = self.db.read_bytes()
        self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('due', now=now).stdout)], ['2026-01-10'])
        self.assertEqual(self.db.read_bytes(), before)
        self.run_cli('tick', now=now)
        hist = json.loads(self.run_cli('history', tid).stdout)
        self.assertEqual([r['status'] for r in hist['occurrences']], ['pending', 'superseded', 'superseded', 'superseded'])
        self.assertEqual(hist['reminder_claims'][0]['claimed_at'], 'saved')
        self.assertEqual(len(hist['events']), 1)
        self.run_cli('tick', now=now)
        self.assertEqual(json.loads(self.run_cli('history', tid).stdout)['events'], hist['events'])
        self.run_cli('complete', tid, '2026-02-10', now=now, ok=False)
        self.run_cli('complete', tid, now=now)
        self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('due', now='2027-01-11T10:00:00Z').stdout)], ['2026-05-10'])

    def test_stop_is_terminal_idempotent_preserves_history(self):
        tid = self.add_task('--monthly-day', '10')
        self.run_cli('tick')
        before = json.loads(self.run_cli('history', tid).stdout)
        self.assertEqual(json.loads(self.run_cli('stop', tid).stdout)['state'], 'stopped')
        self.run_cli('stop', tid)
        self.run_cli('resume', tid, ok=False)
        self.run_cli('complete', tid, ok=False)
        self.assertEqual(self.run_cli('tick', now='2027-01-10T10:00:00Z').stdout, '')
        hist = json.loads(self.run_cli('history', tid).stdout)
        self.assertEqual(hist['occurrences'], before['occurrences'])
        self.assertEqual(hist['reminder_claims'], before['reminder_claims'])
        self.assertEqual([e['action'] for e in hist['events']], ['stop'])

    def test_reminder_has_only_title_id_and_short_inline_completion(self):
        tid = self.add_task('--once')
        self.assertEqual(self.run_cli('tick').stdout.strip(), f'Personal task reminders\n• [{int(tid[1:]):03d}] Тестовая задача\n  Complete: `complete {int(tid[1:]):03d}`')

    def test_future_legacy_row_does_not_skip_next_original_schedule(self):
        tid = self.add_task('--monthly-day', '10')
        with closing(sqlite3.connect(self.db)) as con, con:
            for key in ['2026-01-10', '2026-05-10', '2026-12-10']:
                con.execute('INSERT INTO occurrences(task_id,occurrence) VALUES (?,?)', (tid, key))
        self.run_cli('complete', tid, now='2026-04-11T10:00:00Z')
        self.assertEqual(json.loads(self.run_cli('due', now='2026-05-09T10:00:00Z').stdout), [])
        rows = json.loads(self.run_cli('due', now='2026-05-10T10:00:00Z').stdout)
        self.assertEqual([r['occurrence'] for r in rows], ['2026-05-10'])
        self.run_cli('tick', now='2026-05-10T10:00:00Z')
        self.run_cli('complete', tid, now='2026-05-10T10:01:00Z')
        self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('due', now='2026-12-10T10:00:00Z').stdout)], ['2026-06-10'])

    def test_readonly_due_matches_tick_for_unmigrated_and_snoozed_legacy_rows(self):
        tid = self.add_task('--monthly-day', '10')
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute('INSERT INTO occurrences(task_id,occurrence,status,completed_at) VALUES (?,?,?,?)', (tid, '2026-01-10', 'completed', '2026-04-11T10:00:00Z'))
            con.execute('INSERT INTO occurrences(task_id,occurrence,status,snooze_until) VALUES (?,?,?,?)', (tid, '2026-05-10', 'superseded', '2026-05-15'))
            con.execute('ALTER TABLE tasks DROP COLUMN reminder_times')
            con.execute('ALTER TABLE tasks DROP COLUMN weekly_day')
            con.execute('ALTER TABLE tasks DROP COLUMN every_days')
            con.execute('DROP TABLE reminder_slot_claims')
            con.execute('DROP TABLE settings')
        before = self.db.read_bytes()
        self.assertEqual(json.loads(self.run_cli('due', now='2026-05-10T10:00:00Z').stdout), [])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.run_cli('tick', now='2026-05-10T10:00:00Z').stdout, '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-05-15T10:00:00Z').stdout)

    def test_stop_does_not_open_an_unmaterialized_occurrence(self):
        tid = self.add_task('--monthly-day', '10')
        self.run_cli('stop', tid, now='2026-04-11T10:00:00Z')
        self.assertEqual(json.loads(self.run_cli('history', tid).stdout)['occurrences'], [])
        self.assertEqual(json.loads(self.run_cli('due', now='2027-04-11T10:00:00Z').stdout), [])

    def test_stopped_legacy_history_is_not_reconciled_on_later_ticks(self):
        tid = self.add_task('--monthly-day', '10')
        with closing(sqlite3.connect(self.db)) as con, con:
            for key in ['2026-01-10', '2026-02-10']:
                con.execute('INSERT INTO occurrences(task_id,occurrence) VALUES (?,?)', (tid, key))
        self.run_cli('stop', tid)
        before = json.loads(self.run_cli('history', tid).stdout)
        self.run_cli('tick', now='2027-01-11T10:00:00Z')
        self.assertEqual(json.loads(self.run_cli('history', tid).stdout), before)

if __name__ == '__main__':
    unittest.main()
