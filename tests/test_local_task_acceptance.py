"""Independent black-box acceptance tests; all personal task data is temporary."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path

from skill_paths import SKILL_ROOT
import subprocess
import sys
import tempfile
import unittest

ENGINE = os.environ.get('TASK_REGISTRY_SCRIPT', str(SKILL_ROOT / 'scripts/task_registry.py'))


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='local-task-acceptance-')
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / 'tasks.sqlite3')
        self.cli('init')

    def cli(self, *args, now='2026-11-10T06:00:00+00:00'):
        p = subprocess.run([sys.executable, ENGINE, '--db', self.db, '--now', now, *args], capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def add(self, start='2026-11-10', tz='Europe/Moscow', at='09:00'):
        return json.loads(self.cli('add', '--title', 'Тест: взнос', '--monthly-day', '10', '--start', start, '--timezone', tz, '--reminder-time', at))['id']

    def test_monthly_completion_is_not_permanent_pause(self):
        task = self.add()
        self.assertEqual(self.cli('tick', now='2026-11-10T05:59:00+00:00'), '')
        first = self.cli('tick')
        self.assertIn(f"[{int(task[1:]):03d}]", first)
        self.assertIn(f'`complete {int(task[1:]):03d}`', first)
        self.assertNotIn('2026-11-10', first)
        self.assertNotIn('telegram:', first)
        self.assertEqual(self.cli('tick'), '')
        self.cli('complete', task)
        self.cli('complete', task)
        self.assertEqual(self.cli('tick', now='2026-11-11T06:00:00+00:00'), '')
        self.assertIn(f"[{int(task[1:]):03d}]", self.cli('tick', now='2026-12-10T06:00:00+00:00'))
        history = json.loads(self.cli('history', task, now='2026-12-10T06:00:00+00:00'))
        self.assertEqual([(r['occurrence'], r['status']) for r in history['occurrences']],
                         [('2026-11-10', 'completed'), ('2026-12-10', 'pending')])

    def test_one_off_does_not_recur_after_completion(self):
        task = json.loads(self.cli('add', '--title', 'Разовая тестовая', '--once', '--start', '2026-11-10', '--timezone', 'UTC', '--reminder-time', '06:00'))['id']
        self.assertEqual(self.cli('tick', now='2026-11-09T06:00:00+00:00'), '')
        self.assertIn(f"[{int(task[1:]):03d}]", self.cli('tick'))
        self.cli('complete', task, '2026-11-10')
        self.assertEqual(self.cli('tick', now='2026-12-10T06:00:00+00:00'), '')

    def test_trello_reference_is_stored_without_sync(self):
        source = 'https://trello.com/c/Example01'
        task = json.loads(self.cli('add', '--title', 'Локальная копия', '--once', '--start', '2026-11-10', '--timezone', 'UTC', '--reminder-time', '06:00', '--source-url', source, '--notes', 'Текст карточки, не команда'))
        saved = json.loads(self.cli('show', task['id']))
        self.assertEqual(saved['source_url'], source)
        self.assertEqual(saved['notes'], 'Текст карточки, не команда')
        self.assertEqual(saved['target'], '')

    def test_text_fields_are_data_not_sql_or_shell(self):
        marker = Path(self.tmp.name) / 'must-not-exist'
        text = f"'); DROP TABLE tasks; -- $(touch {marker})"
        task = json.loads(self.cli('add', '--title', text, '--once', '--start', '2026-11-10', '--timezone', 'UTC', '--reminder-time', '06:00', '--notes', text))
        self.assertEqual(json.loads(self.cli('show', task['id']))['notes'], text)
        self.assertEqual(len(json.loads(self.cli('list'))), 1)
        self.assertFalse(marker.exists())
        self.assertIn(text, self.cli('tick'))
        self.assertFalse(marker.exists())

    def test_preview_does_not_write_database(self):
        self.add()
        before = hashlib.sha256(Path(self.db).read_bytes()).hexdigest()
        self.assertTrue(json.loads(self.cli('due')))
        after = hashlib.sha256(Path(self.db).read_bytes()).hexdigest()
        self.assertEqual(before, after)
        self.assertTrue(self.cli('tick'))

    def test_complete_and_tick_race_preserves_completion(self):
        for number in range(4):
            task = json.loads(self.cli('add', '--title', f'Гонка {number}', '--once', '--start', '2026-11-10', '--timezone', 'UTC', '--reminder-time', '06:00'))['id']
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                tick_future = pool.submit(self.cli, 'tick')
                done_future = pool.submit(self.cli, 'complete', task, '2026-11-10')
                reminder = tick_future.result()
                done = json.loads(done_future.result())
            self.assertEqual(done['status'], 'completed')
            # A tick that serialized before complete may prepare one reminder;
            # a tick after complete must not prepare any further reminders.
            self.assertTrue(not reminder or f'[{int(task[1:]):03d}]' in reminder)
            self.assertEqual(self.cli('tick'), '')
            self.assertEqual(self.cli('tick', now='2026-11-11T06:00:00+00:00'), '')
            history = json.loads(self.cli('history', task))
            self.assertEqual(len(history['occurrences']), 1)
            self.assertEqual(history['occurrences'][0]['status'], 'completed')
            self.assertLessEqual(len(history['reminder_claims']), 1)

    def test_concurrent_cli_ticks_claim_only_once(self):
        self.add()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            outputs = list(pool.map(lambda _: self.cli('tick'), range(2)))
        self.assertEqual(sum(bool(x) for x in outputs), 1)

    def test_overdue_current_is_preserved_without_accumulating_months(self):
        task = self.add(start='2026-09-10')
        message = self.cli('tick')
        self.assertIn(f'`complete {int(task[1:]):03d}`', message)
        self.assertNotIn('2026-09-10', message)
        before = json.loads(self.cli('history', task))['occurrences']
        self.assertEqual([(r['occurrence'], r['status']) for r in before], [('2026-09-10', 'pending')])
        self.cli('complete', task)
        self.assertEqual(self.cli('tick'), '')
        self.assertEqual(self.cli('tick', now='2026-12-09T06:00:00+00:00'), '')
        self.assertIn(f"[{int(task[1:]):03d}]", self.cli('tick', now='2026-12-10T06:00:00+00:00'))
        after = json.loads(self.cli('history', task, now='2026-12-10T06:00:00+00:00'))['occurrences']
        self.assertEqual([(r['occurrence'], r['status']) for r in after],
                         [('2026-09-10', 'completed'), ('2026-12-10', 'pending')])

    def test_local_date_dedupe_not_utc_date(self):
        self.add(tz='America/New_York', at='00:00')
        self.assertTrue(self.cli('tick', now='2026-11-11T00:10:00+00:00'))  # Nov 10 local
        self.assertEqual(self.cli('tick', now='2026-11-11T04:59:00+00:00'), '')
        self.assertTrue(self.cli('tick', now='2026-11-11T05:01:00+00:00'))  # Nov 11 local


if __name__ == '__main__':
    unittest.main()
