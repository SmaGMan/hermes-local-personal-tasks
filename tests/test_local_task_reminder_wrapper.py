import contextlib
import io
from pathlib import Path

from skill_paths import SKILL_ROOT
import runpy
import sys
import shutil
import tempfile
import unittest
from unittest.mock import patch

RUN_PATH = runpy.run_path


class WrapperTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        home = Path(tmp.name); runtime = home/'scripts/local-personal-tasks/cron'; runtime.mkdir(parents=True)
        self.wrapper = runtime/'local_task_reminders.py'; self.engine = str(home/'skills/productivity/local-personal-tasks/scripts/task_registry.py')
        Path(self.engine).parent.mkdir(parents=True);Path(self.engine).touch()
        self.db = str(home/'local-personal-tasks/tasks.sqlite3')
        shutil.copyfile(SKILL_ROOT/'assets/cron/local_task_reminders.py', self.wrapper)

    def test_dispatches_tick_with_no_extra_output(self):
        self.assertTrue(self.wrapper.is_file(), 'Cron wrapper not implemented')
        old_argv = sys.argv[:]
        try:
            seen_argv = []
            with patch('runpy.run_path', side_effect=lambda *a, **kw: seen_argv.append(sys.argv[:])) as engine, contextlib.redirect_stdout(io.StringIO()) as output:
                RUN_PATH(str(self.wrapper), run_name='__main__')
                engine.assert_called_once_with(self.engine, run_name='__main__')
                # runpy restores argv[0] after returning; inspect at dispatch time.
                self.assertEqual(seen_argv, [[self.engine, '--db', self.db, 'tick']])
                self.assertEqual(output.getvalue(), '')
        finally:
            sys.argv[:] = old_argv

    def test_propagates_engine_failure(self):
        self.assertTrue(self.wrapper.is_file(), 'Cron wrapper not implemented')
        old_argv = sys.argv[:]
        try:
            with patch('runpy.run_path', side_effect=SystemExit(2)):
                with self.assertRaises(SystemExit) as exc:
                    RUN_PATH(str(self.wrapper), run_name='__main__')
                self.assertEqual(exc.exception.code, 2)
        finally:
            sys.argv[:] = old_argv


if __name__ == '__main__':
    unittest.main()
