"""Real wrapper/engine integration, with all state redirected to temporary SQLite."""
import contextlib
import io
import json
import os
from pathlib import Path

from skill_paths import SKILL_ROOT
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ENGINE = os.environ.get('TASK_REGISTRY_SCRIPT', str(SKILL_ROOT / 'scripts/task_registry.py'))
SOURCE = SKILL_ROOT / 'assets/cron/local_task_reminders.py'
RUN_PATH = runpy.run_path


class CompletionWrapperTests(unittest.TestCase):
    def test_wrapper_executes_dynamic_interval_without_external_delivery(self):
        old_argv = sys.argv[:]
        self.addCleanup(lambda: sys.argv.__setitem__(slice(None), old_argv))
        with tempfile.TemporaryDirectory(prefix='completion-wrapper-test-') as directory:
            runtime = Path(directory) / 'scripts/local-personal-tasks/cron'
            runtime.mkdir(parents=True)
            entry = runtime / SOURCE.name
            shutil.copyfile(SOURCE, entry)
            deployed = str(Path(directory) / 'skills/productivity/local-personal-tasks/scripts/task_registry.py')
            Path(deployed).parent.mkdir(parents=True)
            shutil.copyfile(ENGINE, deployed)
            db = str(Path(directory) / 'local-personal-tasks/tasks.sqlite3')

            def cli(*args, now):
                result = subprocess.run([sys.executable, ENGINE, '--db', db, '--now', now, *args], capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            task = cli('add', '--title', 'Isolated wrapper test', '--after-completion-days', '45', '--start', '2026-12-16', '--timezone', 'Europe/London', '--reminder-time', '07:25', now='2026-11-01T22:00:00Z')

            def wrapper(now):
                def inner(path, *args, **kwargs):
                    self.assertEqual(path, deployed)
                    self.assertEqual(sys.argv, [path, '--db', db, 'tick'])
                    sys.argv = [path, '--db', db, '--now', now, 'tick']
                    return RUN_PATH(path, *args, **kwargs)
                with patch('runpy.run_path', side_effect=inner), contextlib.redirect_stdout(io.StringIO()) as output:
                    RUN_PATH(str(entry), run_name='__main__')
                return output.getvalue().strip()

            self.assertEqual(wrapper('2026-12-15T08:00:00Z'), '')
            self.assertIn(f"[{int(task['id'][1:]):03d}]", wrapper('2026-12-16T08:00:00Z'))
            self.assertEqual(wrapper('2026-12-16T08:00:00Z'), '')
            cli('complete', task['id'], now='2026-12-20T20:00:00Z')
            self.assertEqual(wrapper('2027-02-02T08:00:00Z'), '')
            self.assertIn(f"[{int(task['id'][1:]):03d}]", wrapper('2027-02-03T08:00:00Z'))


if __name__ == '__main__':
    unittest.main()
