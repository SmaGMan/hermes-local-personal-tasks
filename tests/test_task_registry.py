"""End-to-end tests; all state is isolated in TemporaryDirectory."""
import concurrent.futures
from contextlib import closing
import json
import os
from pathlib import Path

from skill_paths import SKILL_ROOT
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(os.environ.get('TASK_REGISTRY_SCRIPT', str(SKILL_ROOT / 'scripts/task_registry.py')))

class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / 'tasks.sqlite3'

    def run_cli(self, *args, now='2026-01-10T10:00:00+00:00', ok=True):
        result = subprocess.run([sys.executable, str(SCRIPT), '--db', str(self.db), '--now', now, *args], capture_output=True, text=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def add_task(self, *extra, now='2026-01-10T10:00:00+00:00'):
        result = self.run_cli('add', '--title', 'Тестовая задача', '--start', '2026-01-10', '--timezone', 'Europe/Moscow', '--reminder-time', '09:00', *extra, now=now)
        return json.loads(result.stdout)['id']

    def test_init_creates_empty_durable_rollback_database(self):
        self.run_cli('init')
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute('pragma journal_mode').fetchone()[0], 'delete')
            self.assertEqual(con.execute('select count(*) from tasks').fetchone()[0], 0)
        self.run_cli('init')

    def test_add_show_list_metadata_and_isolation(self):
        task_id = self.add_task('--once', '--source-url', 'https://trello.com/c/abc123', '--notes', 'Копия заметок')
        task = json.loads(self.run_cli('show', task_id).stdout)
        self.assertEqual(task['start'], '2026-01-10')
        self.assertEqual(task['target'], '')
        self.assertEqual(task['notes'], 'Копия заметок')
        self.assertEqual(task['source_url'], 'https://trello.com/c/abc123')
        self.assertEqual(json.loads(self.run_cli('list').stdout)[0]['id'], task_id)
        other = Path(self.temp.name) / 'other.sqlite3'
        result = subprocess.run([sys.executable, str(SCRIPT), '--db', str(other), 'init'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        with closing(sqlite3.connect(other)) as con:
            self.assertEqual(con.execute('select count(*) from tasks').fetchone()[0], 0)

    def test_invalid_inputs_fail_clearly_without_tasks(self):
        for flags in [('--start', '2026-02-30'), ('--start', '20260110'), ('--timezone', 'Mars/Base'), ('--reminder-time', '25:00'), ('--reminder-time', '9:00'), ('--title', '  '), ('--source-url', 'file:///tmp/a')]:
            with self.subTest(flags=flags):
                result = self.run_cli('add', '--once', '--title', 'x', '--start', '2026-01-10', '--timezone', 'UTC', '--reminder-time', '09:00', *flags, ok=False)
                self.assertTrue(result.stderr.startswith('Error: '), result.stderr)
                self.assertNotRegex(result.stderr, '[А-Яа-яЁё]')
        self.run_cli('add', '--monthly-day', '32', '--title', 'x', '--start', '2026-01-10', '--timezone', 'UTC', '--reminder-time', '09:00', ok=False)
        self.run_cli('init', now='2026-01-10T10:00:00', ok=False)
        self.run_cli('init', now='garbage', ok=False)
        self.run_cli('init')
        self.assertEqual(json.loads(self.run_cli('list').stdout), [])
        self.run_cli('show', 'missing', ok=False)

    def test_schedule_help_and_state_errors_are_english(self):
        help_text = self.run_cli('add', '--help').stdout
        self.assertIn('Monday', help_text)
        self.assertIn('Sunday', help_text)
        self.assertNotRegex(help_text, '[А-Яа-яЁё]')
        self.assertIn('Task not found: t000001', self.run_cli('show', '001', ok=False).stderr)
        tid = self.add_task('--once')
        self.run_cli('stop', tid)
        self.assertIn('stopped', self.run_cli('resume', tid, ok=False).stderr)

    def test_oneoff_due_readonly_uses_task_local_date_and_time(self):
        task_id = self.add_task('--once')
        before = self.db.read_bytes()
        self.assertEqual(json.loads(self.run_cli('due', now='2026-01-10T05:59:00Z').stdout), [])
        due = json.loads(self.run_cli('due', now='2026-01-10T06:00:00Z').stdout)
        self.assertEqual([(r['task_id'], r['occurrence']) for r in due], [(task_id, '2026-01-10')])
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(json.loads(self.run_cli('due', now='2026-01-09T20:59:00Z').stdout), [])
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute('select count(*) from occurrences').fetchone()[0], 0)

    def test_monthly_single_open_clamps_and_respects_explicit_start(self):
        task_id = self.add_task('--monthly-day', '31', '--start', '2024-01-31')
        keys = [r['occurrence'] for r in json.loads(self.run_cli('due', now='2024-04-01T10:00:00Z').stdout)]
        self.assertEqual(keys, ['2024-01-31'])
        self.run_cli('complete', task_id, now='2024-01-31T10:00:00Z')
        self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('due', now='2024-02-29T10:00:00Z').stdout)], ['2024-02-29'])
        other = self.add_task('--monthly-day', '10', '--start', '2026-01-11')
        due = json.loads(self.run_cli('due', now='2026-02-10T10:00:00Z').stdout)
        self.assertEqual([r['occurrence'] for r in due if r['task_id'] == other], ['2026-02-10'])
        for day in (29, 30, 31):
            tid = self.add_task('--monthly-day', str(day), '--start', '2025-02-01')
            due = json.loads(self.run_cli('due', now='2025-02-28T10:00:00Z').stdout)
            self.assertEqual([r['occurrence'] for r in due if r['task_id'] == tid], ['2025-02-28'])

    def test_tick_persists_single_open_dedupes_local_day_with_concurrent_processes(self):
        task_id = self.add_task('--monthly-day', '10')
        when = '2026-02-10T10:00:00Z'
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.run_cli('tick', now=when).stdout, range(8)))
        nonempty = [r for r in results if r]
        self.assertEqual(len(nonempty), 1)
        self.assertIn('Personal task reminders', nonempty[0])
        self.assertNotIn('telegram:', nonempty[0])
        self.assertIn(f'`complete {int(task_id[1:]):03d}`', nonempty[0])
        self.assertNotIn('2026-', nonempty[0])
        self.assertEqual(self.run_cli('tick', now='2026-02-10T20:59:00Z').stdout, '')
        self.assertEqual(self.run_cli('tick', now='2026-02-10T21:00:00Z').stdout, '')
        self.assertIn(f"[{int(task_id[1:]):03d}]", self.run_cli('tick', now='2026-02-11T06:00:00Z').stdout)
        self.assertEqual(json.loads(self.run_cli('due', now='2026-02-11T06:00:00Z').stdout), [])
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute('select count(*) from occurrences').fetchone()[0], 1)
            self.assertEqual(con.execute('select count(*) from reminder_claims').fetchone()[0], 2)

    def test_explicit_completion_is_idempotent_and_does_not_complete_next_month(self):
        tid = self.add_task('--monthly-day', '10')
        when = '2026-02-11T10:00:00Z'
        self.run_cli('complete', tid, now=when)
        self.run_cli('complete', tid, '2026-02-12', ok=False, now=when)
        self.run_cli('complete', tid, '2026-03-10', ok=False, now=when)
        self.run_cli('complete', tid, '2026-02-30', ok=False, now=when)
        first = json.loads(self.run_cli('complete', tid, '2026-01-10', now=when).stdout)
        second = json.loads(self.run_cli('complete', tid, '2026-01-10', now='2026-03-12T10:00:00Z').stdout)
        self.assertEqual(first['completed_at'], second['completed_at'])
        due = json.loads(self.run_cli('due', now='2026-03-12T10:00:00Z').stdout)
        self.assertEqual([r['occurrence'] for r in due], ['2026-03-10'])
        self.run_cli('tick', now='2026-03-12T10:00:00Z')
        history = json.loads(self.run_cli('history', tid).stdout)
        self.assertEqual([r['status'] for r in history['occurrences']], ['completed', 'pending'])
        self.assertEqual(len([e for e in history['events'] if e['action'] == 'complete']), 1)
        once = self.add_task('--once')
        self.run_cli('complete', once, '2026-01-10')
        self.assertEqual([r for r in json.loads(self.run_cli('due').stdout) if r['task_id'] == once], [])

    def test_snooze_targets_only_explicit_occurrence_and_keeps_daily_dedupe(self):
        tid = self.add_task('--monthly-day', '10')
        when = '2026-02-11T10:00:00Z'
        self.run_cli('snooze', tid, '2026-01-10', '--until', '2026-02-15', now=when)
        due = json.loads(self.run_cli('due', now=when).stdout)
        self.assertEqual([r['occurrence'] for r in due], [])
        self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('due', now='2026-02-15T06:00:00Z').stdout)], ['2026-01-10'])
        self.run_cli('snooze', tid, '2026-02-10', '--until', '2026-02-10', now=when, ok=False)
        self.run_cli('snooze', tid, '--until', '2026-02-15', now=when, ok=False)
        self.run_cli('snooze', tid, '2026-02-30', '--until', '2026-02-15', now=when, ok=False)
        self.run_cli('snooze', tid, '2026-02-10', '--until', 'bad', now=when, ok=False)
        self.run_cli('tick', now=when)
        self.run_cli('snooze', tid, '2026-01-10', '--until', '2026-02-12', now=when)
        self.assertEqual(self.run_cli('tick', now=when).stdout, '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-02-12T06:00:00Z').stdout)
        self.run_cli('complete', tid, '2026-01-10', now=when)
        self.run_cli('snooze', tid, '2026-01-10', '--until', '2026-02-15', now=when, ok=False)

    def test_pause_resume_keeps_original_pending_archive_retains_history(self):
        tid = self.add_task('--monthly-day', '10')
        self.run_cli('pause', tid)
        self.run_cli('pause', tid)
        self.assertEqual(self.run_cli('tick', now='2026-03-11T10:00:00Z').stdout, '')
        self.assertEqual(json.loads(self.run_cli('due', now='2026-03-11T10:00:00Z').stdout), [])
        self.run_cli('resume', tid, now='2026-03-11T10:00:00Z')
        reminder = self.run_cli('tick', now='2026-03-11T10:00:00Z').stdout
        self.assertIn(f"[{int(tid[1:]):03d}]", reminder)
        self.assertEqual([r['occurrence'] for r in json.loads(self.run_cli('history', tid).stdout)['occurrences']], ['2026-01-10'])
        self.run_cli('archive', tid, now='2026-03-11T10:00:00Z')
        self.run_cli('archive', tid, now='2026-03-11T10:00:00Z')
        self.run_cli('resume', tid, ok=False)
        self.run_cli('pause', tid, ok=False)
        self.assertEqual(self.run_cli('tick', now='2026-04-11T10:00:00Z').stdout, '')
        history = json.loads(self.run_cli('history', tid).stdout)
        self.assertEqual(len(history['occurrences']), 1)
        self.assertEqual([e['action'] for e in history['events']], ['pause', 'resume', 'archive'])
        self.assertEqual(json.loads(self.run_cli('show', tid).stdout)['state'], 'archived')

    def test_edit_changes_title_time_only_without_resetting_claims_or_status(self):
        tid = self.add_task('--monthly-day', '10')
        self.run_cli('tick')
        changed = json.loads(self.run_cli('edit', tid, '--title', 'Новый заголовок', '--reminder-time', '15:00').stdout)
        self.assertEqual(changed['title'], 'Новый заголовок')
        self.assertEqual(changed['reminder_time'], '15:00')
        self.assertEqual(self.run_cli('tick', now='2026-01-10T15:00:00Z').stdout, '')
        self.assertEqual(self.run_cli('tick', now='2026-01-11T11:59:00Z').stdout, '')
        self.assertIn('Новый заголовок', self.run_cli('tick', now='2026-01-11T12:00:00Z').stdout)
        self.run_cli('edit', tid, '--reminder-time', 'nope', ok=False)
        self.run_cli('edit', tid, '--title', '', ok=False)
        self.run_cli('edit', tid, ok=False)
        self.run_cli('edit', tid, '--start', '2026-01-01', ok=False)
        self.run_cli('complete', tid, '2026-01-10')
        self.run_cli('edit', tid, '--title', 'Ещё название')
        self.assertEqual(self.run_cli('tick', now='2026-01-12T12:00:00Z').stdout, '')
        self.assertEqual(json.loads(self.run_cli('show', tid).stdout)['monthly_day'], 10)

if __name__ == '__main__':
    unittest.main()
