"""Completion-relative recurrence: real CLI, isolated SQLite, override supported."""
import concurrent.futures
import json
import os
from pathlib import Path

from skill_paths import SKILL_ROOT
import subprocess
import sys
import tempfile
import unittest

ENGINE = os.environ.get('TASK_REGISTRY_SCRIPT', str(SKILL_ROOT / 'scripts/task_registry.py'))


class CompletionIntervalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='completion-interval-')
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'tasks.sqlite3'

    def cli(self, *args, now='2026-01-01T12:00:00Z', ok=True):
        p = subprocess.run([sys.executable, ENGINE, '--db', str(self.db), '--now', now, *args], capture_output=True, text=True, timeout=20)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0, p.stdout)
        return p.stdout.strip()

    def add(self, days='5', start='2026-01-01', times='00:00'):
        return json.loads(self.cli('add', '--title', 'Temporary test only', '--start', start, '--after-completion-days', days, '--timezone', 'Europe/London', '--reminder-times', times))

    def history(self, tid):
        return json.loads(self.cli('history', tid))

    def due(self, now):
        return json.loads(self.cli('due', now=now))

    def test_cli_persists_distinct_mode_and_validates_positive_integer(self):
        task = self.add()
        self.assertEqual((task['kind'], task['every_days']), ('completion_interval', 5))
        for value in ('0', '-2', '1.5', 'abc'):
            self.cli('add', '--title', 'invalid', '--start', '2026-01-01', '--after-completion-days', value, ok=False)
        for mode in (('--once',), ('--every-days', '2'), ('--weekly-day', '1'), ('--monthly-day', '1')):
            self.cli('add', '--title', 'invalid', '--start', '2026-01-01', '--after-completion-days', '5', *mode, ok=False)
        self.assertEqual(len(json.loads(self.cli('list'))), 1)

    def test_first_start_overdue_no_backlog_and_readonly_preview(self):
        tid = self.add()['id']
        self.assertEqual(self.due('2025-12-31T12:00:00Z'), [])
        before = self.db.read_bytes()
        self.assertEqual([r['occurrence'] for r in self.due('2026-01-01T12:00:00Z')], ['2026-01-01'])
        self.assertEqual(before, self.db.read_bytes())
        self.cli('tick', now='2026-02-10T12:00:00Z')
        self.cli('tick', now='2026-03-10T12:00:00Z')
        self.assertEqual([r['occurrence'] for r in self.history(tid)['occurrences']], ['2026-01-01'])
        before = self.db.read_bytes()
        self.assertEqual([r['occurrence'] for r in self.due('2026-04-10T12:00:00Z')], ['2026-01-01'])
        self.assertEqual(before, self.db.read_bytes())

    def test_late_complete_explicit_and_current_second_cycle_idempotency(self):
        tid = self.add()['id']
        done = json.loads(self.cli('complete', tid, '2026-01-01', now='2026-01-19T12:00:00Z'))
        self.assertEqual(done['occurrence'], '2026-01-01')
        self.assertEqual(self.due('2026-01-23T23:59:00Z'), [])
        self.assertEqual([r['occurrence'] for r in self.due('2026-01-24T00:00:00Z')], ['2026-01-24'])
        # Retrying an old explicit completion must not complete today's new occurrence.
        again = json.loads(self.cli('complete', tid, '2026-01-01', now='2026-01-24T12:00:00Z'))
        self.assertEqual(done, again)
        second = json.loads(self.cli('complete', tid, now='2026-02-02T12:00:00Z'))
        self.assertEqual(second['occurrence'], '2026-01-24')
        self.assertEqual(second, json.loads(self.cli('complete', tid, now='2026-02-02T13:00:00Z')))
        self.assertEqual(self.due('2026-02-06T23:59:00Z'), [])
        self.assertEqual([r['occurrence'] for r in self.due('2026-02-07T00:00:00Z')], ['2026-02-07'])
        h = self.history(tid)
        self.assertEqual(len(h['occurrences']), 2)
        self.assertEqual(len([e for e in h['events'] if e['action'] == 'complete']), 2)

    def test_london_calendar_days_across_dst_and_utc_midnight(self):
        cases = (
            # London is already March 30; UTC is still March 29 (spring DST).
            ('2026-03-28', '2026-03-29T23:30:00Z', '2026-03-30T22:59:00Z', '2026-03-30T23:00:00Z', '2026-03-31'),
            # Crossing autumn fallback: calendar midnight, not 24h after completion.
            ('2026-10-23', '2026-10-24T22:30:00Z', '2026-10-24T22:59:00Z', '2026-10-24T23:00:00Z', '2026-10-25'),
            ('2026-03-27', '2026-03-28T23:30:00Z', '2026-03-28T23:59:00Z', '2026-03-29T00:00:00Z', '2026-03-29'),
        )
        for start, completed, before, activation, expected in cases:
            with self.subTest(completed=completed):
                tid = self.add(days='1', start=start)['id']
                self.cli('complete', tid, now=completed)
                self.assertNotIn(tid, [r['task_id'] for r in self.due(before)])
                db_before = self.db.read_bytes()
                self.assertEqual([r['occurrence'] for r in self.due(activation) if r['task_id'] == tid], [expected])
                self.assertEqual(db_before, self.db.read_bytes())

    def test_early_complete_before_slot_but_not_before_activation(self):
        tid = self.add(times='09:25')['id']
        self.cli('complete', tid, now='2025-12-31T23:59:00Z', ok=False)
        self.cli('complete', tid, '2026-01-01', now='2025-12-31T23:59:00Z', ok=False)
        self.assertEqual(self.history(tid)['occurrences'], [])
        done = json.loads(self.cli('complete', tid, now='2026-01-01T00:01:00Z'))
        self.cli('complete', tid, '2026-01-06', now='2026-01-05T12:00:00Z', ok=False)
        self.assertEqual(self.due('2026-01-06T09:24:00Z'), [])
        second = json.loads(self.cli('complete', tid, now='2026-01-06T00:01:00Z'))
        self.assertEqual(second['occurrence'], '2026-01-06')
        self.assertEqual(done, json.loads(self.cli('complete', tid, '2026-01-01', now='2026-02-01T12:00:00Z')))

    def test_snooze_dynamic_date_does_not_reanchor_completion(self):
        tid = self.add()['id']
        self.cli('complete', tid, now='2026-01-02T12:00:00Z')
        self.cli('snooze', tid, '2026-01-07', '--until', '2026-01-12', now='2026-01-06T12:00:00Z', ok=False)
        self.cli('snooze', tid, '2026-01-07', '--until', '2026-01-12', now='2026-01-07T12:00:00Z')
        self.assertEqual(self.due('2026-01-11T12:00:00Z'), [])
        self.assertEqual([r['occurrence'] for r in self.due('2026-01-12T12:00:00Z')], ['2026-01-07'])
        self.cli('complete', tid, now='2026-01-13T12:00:00Z')
        self.assertEqual(self.due('2026-01-17T12:00:00Z'), [])
        self.assertEqual([r['occurrence'] for r in self.due('2026-01-18T12:00:00Z')], ['2026-01-18'])

    def test_pause_resume_stop_keep_single_open_and_history(self):
        tid = self.add()['id']
        self.cli('pause', tid)
        self.assertEqual(self.cli('tick', now='2026-04-01T12:00:00Z'), '')
        self.cli('resume', tid, now='2026-04-01T12:00:00Z')
        self.assertEqual([r['occurrence'] for r in self.history(tid)['occurrences']], ['2026-01-01'])
        self.assertIn(f"[{int(tid[1:]):03d}]", self.cli('tick', now='2026-04-01T12:00:00Z'))
        self.cli('complete', tid, now='2026-04-01T12:00:00Z')
        self.cli('pause', tid, now='2026-04-02T12:00:00Z')
        self.assertEqual(self.cli('tick', now='2026-06-01T12:00:00Z'), '')
        self.cli('resume', tid, now='2026-06-01T12:00:00Z')
        self.assertEqual([r['occurrence'] for r in self.history(tid)['occurrences']], ['2026-01-01', '2026-04-06'])
        old = self.history(tid)['occurrences']
        self.cli('stop', tid, now='2026-06-01T12:00:00Z')
        self.cli('stop', tid, now='2026-06-01T12:00:00Z')
        self.cli('resume', tid, ok=False)
        self.cli('complete', tid, now='2026-06-01T12:00:00Z', ok=False)
        self.assertEqual(self.cli('tick', now='2027-06-01T12:00:00Z'), '')
        self.assertEqual(self.history(tid)['occurrences'], old)
        self.assertEqual(len([e for e in self.history(tid)['events'] if e['action'] == 'stop']), 1)

    def test_out_of_range_interval_rejected_without_new_task(self):
        self.add()
        for value in ('3652059', '1000000000000000000000000000'):
            self.cli('add', '--title', 'invalid range', '--start', '2026-01-01', '--after-completion-days', value, ok=False)
        self.assertEqual(len(json.loads(self.cli('list'))), 1)

    def test_completion_at_date_ceiling_does_not_break_other_tasks(self):
        tid = self.add(days='45', start='9999-12-30')['id']
        self.cli('complete', tid, now='9999-12-30T12:00:00Z')
        other = json.loads(self.cli('add', '--title', 'Other task', '--once', '--start', '9999-12-31', '--timezone', 'UTC', '--reminder-time', '00:00'))['id']
        self.assertEqual([r['task_id'] for r in self.due('9999-12-31T12:00:00Z')], [other])
        self.assertIn(f"[{int(other[1:]):03d}]", self.cli('tick', now='9999-12-31T12:00:00Z'))

    def test_concurrent_complete_tick_retries_on_dynamic_occurrence(self):
        tid = self.add()['id']
        self.cli('complete', tid)
        for now, key in (('2026-01-19T12:00:00Z', '2026-01-06'), ('2026-02-19T12:00:00Z', '2026-01-24')):
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                jobs = [pool.submit(self.cli, 'tick', now=now), pool.submit(self.cli, 'complete', tid, key, now=now)]
                jobs += [pool.submit(self.cli, 'complete', tid, now=now) for _ in range(4)]
                results = [j.result() for j in jobs]
            self.assertTrue(all(json.loads(result)['occurrence'] == key for result in results[1:]))
            self.assertEqual(self.cli('tick', now=now), '')
        h = self.history(tid)
        self.assertEqual([r['occurrence'] for r in h['occurrences']], ['2026-01-01', '2026-01-06', '2026-01-24'])
        self.assertTrue(all(r['status'] == 'completed' for r in h['occurrences']))
        self.assertEqual(len([e for e in h['events'] if e['action'] == 'complete']), 3)
        self.assertLessEqual(len(h['reminder_claims']), 2)


if __name__ == '__main__':
    unittest.main()
