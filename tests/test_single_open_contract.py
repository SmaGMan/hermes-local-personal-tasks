"""Independent black-box acceptance of the recurrence contract; temp DBs only."""
import concurrent.futures
import hashlib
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
LEGACY = str(Path(__file__).resolve().with_name('fixtures') / 'legacy_task_registry.py')

class UserContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='single-open-contract-')
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / 'tasks.sqlite3')

    def run_cli(self, *args, now='2026-03-15T12:00:00Z', engine=ENGINE, ok=True):
        p = subprocess.run([sys.executable, engine, '--db', self.db, '--now', now, *args], capture_output=True, text=True, timeout=20)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0, p.stdout)
        return p.stdout.strip()

    def add(self, *mode, start='2026-01-10', engine=ENGINE, timezone='UTC'):
        return json.loads(self.run_cli('add', '--title', 'Оплатить тестовый сервер', '--start', start, '--timezone', timezone, '--reminder-times', '00:00,13:25,20:25', *mode, engine=engine))['id']

    def history(self, tid):
        return json.loads(self.run_cli('history', tid))

    def test_human_reminder_has_short_copyable_command_without_metadata(self):
        tid = self.add('--once')
        text = self.run_cli('tick')
        self.assertIn(f'`complete {int(tid[1:]):03d}`', text)
        self.assertIn('Оплатить тестовый сервер', text)
        self.assertNotIn('telegram:', text)
        self.assertNotIn('экземпляр', text)
        self.assertNotIn('2026-01-10', text)

    def test_monthly_late_completion_skips_missed_periods(self):
        tid = self.add('--monthly-day', '10')
        self.run_cli('tick')
        self.assertEqual([x['occurrence'] for x in self.history(tid)['occurrences']], ['2026-01-10'])
        done = json.loads(self.run_cli('complete', tid))
        self.assertEqual((done['status'], done['occurrence']), ('completed', '2026-01-10'))
        self.assertEqual(self.run_cli('tick', now='2026-04-09T12:00:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-04-10T12:00:00Z'))
        self.assertEqual([x['occurrence'] for x in self.history(tid)['occurrences']], ['2026-01-10', '2026-04-10'])

    def test_weekly_retains_original_weekday_after_late_completion(self):
        tid = self.add('--weekly-day', '2', start='2026-01-06')
        self.run_cli('tick', now='2026-01-25T12:00:00Z')
        self.run_cli('complete', tid, now='2026-01-25T12:00:00Z')
        self.assertEqual(self.run_cli('tick', now='2026-01-26T12:00:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-01-27T12:00:00Z'))
        self.assertEqual([x['occurrence'] for x in self.history(tid)['occurrences']], ['2026-01-06', '2026-01-27'])

    def test_interval_retains_start_anchor_after_late_completion(self):
        tid = self.add('--every-days', '5', start='2026-01-01')
        self.run_cli('complete', tid, now='2026-01-19T12:00:00Z')
        self.assertEqual(self.run_cli('tick', now='2026-01-20T12:00:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-01-21T12:00:00Z'))
        self.assertEqual([x['occurrence'] for x in self.history(tid)['occurrences']], ['2026-01-01', '2026-01-21'])

    def test_complete_before_daily_slot_and_retry_are_idempotent(self):
        tid = json.loads(self.run_cli('add', '--title', 'Рано выполнено', '--once', '--start', '2026-03-15', '--timezone', 'Europe/London'))['id']
        done = json.loads(self.run_cli('complete', tid, now='2026-03-15T07:00:00Z'))
        again = json.loads(self.run_cli('complete', tid, now='2026-03-15T07:01:00Z'))
        self.assertEqual(done, again)
        self.assertEqual(self.run_cli('tick'), '')
        self.assertEqual(len([e for e in self.history(tid)['events'] if e['action'] == 'complete']), 1)

    def test_completion_uses_local_not_utc_date_for_next_period(self):
        tid = self.add('--monthly-day', '10', start='2025-12-10', timezone='America/New_York')
        self.run_cli('complete', tid, now='2026-01-10T00:30:00Z')
        self.assertEqual(self.run_cli('tick', now='2026-01-10T04:59:00Z'), '')
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-01-10T05:00:00Z'))
        self.assertEqual([x['occurrence'] for x in self.history(tid)['occurrences']], ['2025-12-10', '2026-01-10'])

    def test_short_complete_concurrent_retries_do_not_spawn_backlog(self):
        tid = self.add('--monthly-day', '10')
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(lambda _: json.loads(self.run_cli('complete', tid)), range(6)))
        self.assertTrue(all(x['status'] == 'completed' for x in rows))
        history = self.history(tid)
        self.assertEqual(len(history['occurrences']), 1)
        self.assertEqual(len([e for e in history['events'] if e['action'] == 'complete']), 1)
        self.assertEqual(self.run_cli('tick'), '')

    def test_tick_and_short_complete_race_do_not_create_a_second_instance(self):
        for _ in range(6):
            tid = self.add('--monthly-day', '10')
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                tick = pool.submit(self.run_cli, 'tick')
                first = pool.submit(self.run_cli, 'complete', tid)
                retry = pool.submit(self.run_cli, 'complete', tid)
                tick.result()
                self.assertEqual(json.loads(first.result())['status'], 'completed')
                self.assertEqual(json.loads(retry.result())['status'], 'completed')
            h = self.history(tid)
            self.assertEqual(len(h['occurrences']), 1)
            self.assertEqual(h['occurrences'][0]['status'], 'completed')
            self.assertEqual(len([e for e in h['events'] if e['action'] == 'complete']), 1)
            self.assertLessEqual(len(h['reminder_slot_claims']), 1)
            self.assertEqual(self.run_cli('tick'), '')

    def test_stop_is_permanent_idempotent_and_preserves_history(self):
        tid = self.add('--monthly-day', '10')
        self.run_cli('tick')
        old = self.history(tid)
        self.assertEqual(json.loads(self.run_cli('stop', tid))['state'], 'stopped')
        self.run_cli('stop', tid)
        self.assertEqual(self.run_cli('tick', now='2027-05-10T12:00:00Z'), '')
        self.run_cli('resume', tid, ok=False)
        after = self.history(tid)
        self.assertEqual(after['occurrences'], old['occurrences'])
        self.assertEqual(after['reminder_slot_claims'], old['reminder_slot_claims'])
        self.assertEqual(len([e for e in after['events'] if e['action'] == 'stop']), 1)

    def test_stopping_future_task_does_not_materialize_an_instance(self):
        tid = self.add('--weekly-day', '2', start='2026-04-01')
        self.run_cli('stop', tid)
        self.assertEqual(self.history(tid)['occurrences'], [])
        self.assertEqual(self.run_cli('tick', now='2026-12-15T12:00:00Z'), '')
        self.assertEqual(self.history(tid)['occurrences'], [])

    def test_cannot_complete_before_start_or_a_noncurrent_date(self):
        tid = self.add('--monthly-day', '10', start='2026-04-10')
        self.run_cli('complete', tid, ok=False)
        self.assertEqual(self.history(tid)['occurrences'], [])
        other = self.add('--monthly-day', '10')
        self.run_cli('complete', other, '2026-02-10', ok=False)
        self.assertFalse(any(x['status'] == 'completed' for x in self.history(other)['occurrences']))

    def test_pause_keeps_the_oldest_outstanding_without_new_instances(self):
        tid = self.add('--monthly-day', '10')
        self.run_cli('tick', now='2026-01-10T12:00:00Z')
        self.run_cli('pause', tid, now='2026-01-15T12:00:00Z')
        self.assertEqual(self.run_cli('tick', now='2026-04-15T12:00:00Z'), '')
        self.run_cli('resume', tid, now='2026-04-15T12:00:00Z')
        self.assertEqual([x['occurrence'] for x in self.history(tid)['occurrences']], ['2026-01-10'])
        self.assertIn(f"[{int(tid[1:]):03d}]", self.run_cli('tick', now='2026-04-15T12:00:00Z'))

    def test_legacy_backlog_migration_preserves_audit_and_readonly_preview(self):
        tid = self.add('--monthly-day', '10', engine=LEGACY)
        self.run_cli('complete', tid, '2026-01-10', engine=LEGACY, now='2026-01-10T12:00:00Z')
        self.run_cli('tick', engine=LEGACY, now='2026-03-10T12:00:00Z')
        old = json.loads(self.run_cli('history', tid, engine=LEGACY))
        before = hashlib.sha256(Path(self.db).read_bytes()).digest()
        preview = json.loads(self.run_cli('due', now='2026-03-11T12:00:00Z'))
        self.assertEqual([r['occurrence'] for r in preview], ['2026-02-10'])
        self.assertEqual(before, hashlib.sha256(Path(self.db).read_bytes()).digest())
        self.run_cli('init', now='2026-03-11T12:00:00Z')
        h = self.history(tid)
        self.assertEqual(len(h['occurrences']), len(old['occurrences']))
        self.assertEqual(h['occurrences'][0], old['occurrences'][0])
        self.assertEqual(h['reminder_slot_claims'], old['reminder_slot_claims'])
        self.assertEqual([r['occurrence'] for r in h['occurrences'] if r['status'] == 'pending'], ['2026-02-10'])
        self.assertEqual(h['occurrences'][2]['status'], 'superseded')
        events = h['events']
        self.run_cli('init', now='2026-03-11T12:00:00Z')
        self.assertEqual(self.history(tid)['events'], events)

if __name__ == '__main__':
    unittest.main()
