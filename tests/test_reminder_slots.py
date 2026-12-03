"""Slot/default regression tests. All task data is temporary."""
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

ENGINE = os.environ.get('TASK_REGISTRY_SCRIPT', str(SKILL_ROOT / 'scripts/task_registry.py'))


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / 'tasks.sqlite3')
        # Multi-slot profile fixture; factory defaults are tested separately.
        self.cli('defaults', '--timezone', 'Europe/London', '--reminder-times', '08:25,13:25,20:25')

    def cli(self, *args, now='2026-01-10T08:25:00Z', ok=True):
        p = subprocess.run([sys.executable, ENGINE, '--db', self.db, '--now', now, *args], text=True, capture_output=True, timeout=20)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0)
        return p.stdout.strip()

    def add(self, *extra):
        return json.loads(self.cli('add', '--title', 'Тестовая задача', '--once', '--start', '2026-01-10', *extra))['id']

    def test_three_daily_slots_stop_after_completion(self):
        tid = self.add()
        self.assertEqual(self.cli('tick', now='2026-01-10T08:24:00Z'), '')
        for when in ['2026-01-10T08:25:00Z', '2026-01-10T13:25:00Z', '2026-01-10T20:25:00Z']:
            self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now=when))
            self.assertEqual(self.cli('tick', now=when), '')
        self.assertEqual(self.cli('tick', now='2026-01-11T08:24:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now='2026-01-11T08:25:00Z'))
        self.cli('complete', tid, '2026-01-10', now='2026-01-11T09:00:00Z')
        self.assertEqual(self.cli('tick', now='2026-01-11T13:25:00Z'), '')
        self.assertEqual(self.cli('tick', now='2026-01-11T20:25:00Z'), '')

    def test_edit_times_preserves_title_and_completion(self):
        tid = self.add()
        self.cli('edit', tid, '--reminder-times', '09:00,17:00')
        self.assertEqual(self.cli('tick', now='2026-01-10T08:25:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now='2026-01-10T09:00:00Z'))
        self.cli('edit', tid, '--title', 'Другое название')
        self.assertEqual(json.loads(self.cli('show', tid))['reminder_times'], ['09:00', '17:00'])
        self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now='2026-01-10T17:00:00Z'))
        self.cli('edit', tid, '--reminder-time', '19:00')
        self.assertEqual(json.loads(self.cli('show', tid))['reminder_times'], ['19:00'])
        self.cli('complete', tid, '2026-01-10', now='2026-01-10T17:01:00Z')
        self.cli('edit', tid, '--reminder-times', '09:00,18:00')
        self.assertEqual(self.cli('tick', now='2026-01-10T20:00:00Z'), '')

    def test_invalid_multi_times_do_not_create_tasks(self):
        for value in ['', '09:00,09:00', '24:00,13:25']:
            self.cli('add', '--title', 'Bad', '--once', '--start', '2026-01-10', '--reminder-times', value, ok=False)
        self.cli('init')
        self.assertEqual(json.loads(self.cli('list')), [])

    def test_london_winter_and_summer_clock(self):
        tid = self.add()
        for before, at in [('2026-01-11T08:24:00Z', '2026-01-11T08:25:00Z'), ('2026-07-11T07:24:00Z', '2026-07-11T07:25:00Z')]:
            self.assertEqual(self.cli('tick', now=before), '')
            self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now=at))

    def test_missed_slots_do_not_send_a_burst(self):
        tid = self.add()
        rows = json.loads(self.cli('due', now='2026-01-10T14:00:00Z'))
        self.assertEqual([r['slot'] for r in rows], ['13:25'])
        self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now='2026-01-10T14:00:00Z'))
        self.assertEqual(self.cli('tick', now='2026-01-10T14:01:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now='2026-01-10T20:25:00Z'))

    def test_multi_slot_concurrency_and_readonly_due(self):
        self.add()
        before = Path(self.db).read_bytes()
        self.assertTrue(json.loads(self.cli('due')))
        self.assertEqual(Path(self.db).read_bytes(), before)
        for when in ['2026-01-10T08:25:00Z', '2026-01-10T13:25:00Z']:
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                messages = list(pool.map(lambda _: self.cli('tick', now=when), range(6)))
            self.assertEqual(sum(bool(x) for x in messages), 1)

    def test_legacy_migration_preserves_single_time_claims(self):
        tid = self.add('--timezone', 'UTC', '--reminder-time', '09:00')
        self.cli('tick', now='2026-01-10T09:00:00Z')
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute('ALTER TABLE tasks DROP COLUMN reminder_times')
            con.execute('DROP TABLE reminder_slot_claims')
            con.execute('DROP TABLE settings')
        self.cli('init')
        saved = json.loads(self.cli('show', tid))
        self.assertEqual(saved['reminder_times'], ['09:00'])
        self.assertEqual(self.cli('tick', now='2026-01-10T20:00:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now='2026-01-11T09:00:00Z'))
        self.assertEqual(len(json.loads(self.cli('history', tid))['reminder_claims']), 2)

    def test_persistent_defaults_and_task_inheritance(self):
        defaults = json.loads(self.cli('defaults'))
        self.assertEqual(defaults, {'timezone': 'Europe/London', 'reminder_times': ['08:25', '13:25', '20:25'],
                                    'reminder_heading': 'Personal task reminders', 'completion_label': 'Complete'})
        tid = self.add()
        task = json.loads(self.cli('show', tid))
        self.assertEqual(task['timezone'], 'Europe/London')
        self.assertEqual(task['reminder_times'], ['08:25', '13:25', '20:25'])
        self.cli('defaults', '--timezone', 'UTC', '--reminder-times', '10:00,18:00')
        next_task = json.loads(self.cli('show', self.add()))
        self.assertEqual(next_task['timezone'], 'UTC')
        self.assertEqual(next_task['reminder_times'], ['10:00', '18:00'])
        self.assertEqual(json.loads(self.cli('show', tid))['reminder_times'], ['08:25', '13:25', '20:25'])


if __name__ == '__main__':
    unittest.main()
