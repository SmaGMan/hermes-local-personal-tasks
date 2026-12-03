"""Reminder presentation and numeric task aliases; isolated CLI tests."""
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


class ReminderFormatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='reminder-format-')
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'tasks.sqlite3'

    def cli(self, *args):
        p = subprocess.run([sys.executable, ENGINE, '--db', str(self.db), '--now', '2026-11-05T12:00:00Z', *args], capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def add(self, title):
        return json.loads(self.cli('add', '--title', title, '--start', '2026-11-05', '--once', '--timezone', 'UTC', '--reminder-time', '09:00'))['id']

    def test_exact_format_with_blank_line_and_copyable_numeric_command(self):
        self.add('Первая задача')
        self.add('Вторая задача')
        self.assertEqual(self.cli('tick'), 'Personal task reminders\n• [001] Первая задача\n  Complete: `complete 001`\n\n• [002] Вторая задача\n  Complete: `complete 002`')
        self.assertEqual(self.cli('tick'), '')

    def test_profile_labels_render_existing_tasks_without_changing_due_or_claims(self):
        tid = self.add('Задача 日本語')
        preview = self.cli('due')
        history = self.cli('history', tid)
        task = self.cli('show', tid)
        self.cli('defaults', '--reminder-heading', 'Личные задачи')
        self.cli('defaults', '--completion-label', 'Готово')
        self.assertEqual(json.loads(self.cli('defaults')), {
            'timezone': 'UTC', 'reminder_times': ['09:00'],
            'reminder_heading': 'Личные задачи', 'completion_label': 'Готово',
        })
        before = self.db.read_bytes()
        self.assertEqual(self.cli('due'), preview)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.cli('show', tid), task)
        self.assertEqual(self.cli('history', tid), history)
        self.assertEqual(self.cli('tick'), 'Личные задачи\n• [001] Задача 日本語\n  Готово: `complete 001`')
        claimed = self.cli('history', tid)
        self.cli('defaults', '--completion-label', 'Done')
        self.assertEqual(self.cli('tick'), '')
        self.assertEqual(self.cli('history', tid), claimed)
        self.assertEqual(json.loads(self.cli('complete', '001'))['task_id'], tid)

    def test_missing_label_keys_do_not_override_older_settings(self):
        self.cli('defaults', '--timezone', 'Asia/Tokyo', '--reminder-times', '14:15')
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("DELETE FROM settings WHERE key IN ('reminder_heading', 'completion_label')")
            con.execute('INSERT INTO settings VALUES (?,?)', ('other_setting', '"unchanged"'))
        defaults = json.loads(self.cli('defaults', '--completion-label', 'Done'))
        self.assertEqual(defaults, {'timezone': 'Asia/Tokyo', 'reminder_times': ['14:15'],
                                    'reminder_heading': 'Personal task reminders', 'completion_label': 'Done'})
        self.cli('init')
        self.assertEqual(json.loads(self.cli('defaults')), defaults)
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute("SELECT value FROM settings WHERE key='other_setting'").fetchone()[0], '"unchanged"')

    def test_invalid_labels_reject_the_whole_defaults_update(self):
        previous = self.cli('defaults')
        for flag in ('--reminder-heading', '--completion-label'):
            bad_values = ['', '  ', 'two\nlines', 'ends in newline\n', 'tab\tstop', 'escape\x1b', 'line\u2028break']
            if flag == '--completion-label':
                bad_values += ['Complete:', '完了：']
            for value in bad_values:
                with self.subTest(flag=flag, value=value):
                    result = subprocess.run([sys.executable, ENGINE, '--db', str(self.db), 'defaults',
                                             '--timezone', 'Asia/Tokyo', flag, value],
                                            capture_output=True, text=True, timeout=20)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(flag, result.stderr)
                    self.assertEqual(self.cli('defaults'), previous)

    def test_numeric_aliases_preserve_canonical_ids_and_completion_history(self):
        tid = self.add('Первая задача')
        self.assertEqual(json.loads(self.cli('show', '001'))['id'], tid)
        self.cli('edit', '001', '--title', 'Новое имя')
        self.assertEqual(json.loads(self.cli('show', tid))['title'], 'Новое имя')
        first = json.loads(self.cli('complete', '001'))
        self.assertEqual(first['task_id'], tid)
        self.assertEqual(first, json.loads(self.cli('complete', tid)))
        self.assertEqual(len(json.loads(self.cli('history', '001'))['events']), 2)
        self.assertEqual(self.cli('tick'), '')
        self.cli('stop', '001')
        self.assertEqual(json.loads(self.cli('show', tid))['state'], 'stopped')

    def test_numbers_above_999_not_truncated_or_aliased_to_another_task(self):
        self.add('Старая')
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE sqlite_sequence SET seq=999 WHERE name='tasks'")
        tid = self.add('Тысячная')
        self.assertEqual(tid, 't001000')
        self.assertIn('• [1000] Тысячная\n  Complete: `complete 1000`', self.cli('tick'))
        self.assertEqual(json.loads(self.cli('complete', '1000'))['task_id'], tid)
        self.assertEqual(json.loads(self.cli('show', '001'))['id'], 't000001')


if __name__ == '__main__':
    unittest.main()
