"""Exercise the installed layout using only synthetic profile data."""
from contextlib import closing
import json
import os
from pathlib import Path
import stat

from skill_paths import SKILL_ROOT
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ENGINE = SKILL_ROOT / 'scripts/task_registry.py'
SETUP = SKILL_ROOT / 'scripts/cron_layout.py'
ENTRY = SKILL_ROOT / 'assets/cron/local_task_reminders.py'


class PortableTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.profile = Path(tmp.name) / 'profile'
        self.env = dict(os.environ, HERMES_HOME=str(self.profile), HOME=tmp.name)
        self.db = self.profile / 'local-personal-tasks/tasks.sqlite3'

    def cli(self, *args, env=None):
        return subprocess.check_output([sys.executable, ENGINE, *args], env=self.env if env is None else env, text=True, timeout=20)

    def test_profile_db_outside_package_even_without_current_directory(self):
        # Inspect without invoking main(): a legacy engine must not touch its own database.
        cmd = 'import runpy,sys; print(runpy.run_path(sys.argv[1])["DEFAULT_DB"])'
        resolved = subprocess.check_output([sys.executable, '-c', cmd, ENGINE], env=self.env, text=True).strip()
        self.assertEqual(Path(resolved), self.db)
        self.assertFalse(self.db.exists())
        self.assertEqual(Path(json.loads(self.cli('init'))['database']), self.db)
        self.assertTrue(self.db.is_file())

    def test_fresh_defaults_no_personal_route_and_user_defaults_win(self):
        args = ['--db', str(self.db)]
        self.assertEqual(json.loads(self.cli(*args, 'defaults')), {'timezone': 'UTC', 'reminder_times': ['09:00'],
                                    'reminder_heading': 'Personal task reminders', 'completion_label': 'Complete'})
        self.cli(*args, 'defaults', '--timezone', 'Asia/Tokyo', '--reminder-times', '14:15,19:30')
        task = json.loads(self.cli(*args, 'add', '--once', '--start', '2000-01-01', '--title', 'Example'))
        self.assertEqual((task['target'], task['timezone'], task['reminder_times']), ('', 'Asia/Tokyo', ['14:15', '19:30']))

    @unittest.skipUnless(os.name == 'posix', 'permission mode check requires POSIX')
    def test_new_database_and_data_directory_are_private_under_any_umask(self):
        # The engine must not rely on the process umask for personal data permissions.
        for umask in (0o022, 0o077):
            with tempfile.TemporaryDirectory() as td:
                profile = Path(td) / 'profile'
                db = profile / 'local-personal-tasks' / 'tasks.sqlite3'
                env = dict(self.env, HERMES_HOME=str(profile))
                subprocess.check_output([sys.executable, ENGINE, '--db', str(db), 'init'], env=env,
                                        text=True, timeout=20, preexec_fn=lambda: os.umask(umask))
                self.assertEqual(stat.S_IMODE(db.stat().st_mode), 0o600, oct(umask))
                self.assertEqual(stat.S_IMODE(db.parent.stat().st_mode), 0o700, oct(umask))
                # A follow-up command keeps the private modes and does not loosen them.
                subprocess.check_output([sys.executable, ENGINE, '--db', str(db), 'add', '--once',
                                         '--start', '2000-01-01', '--title', 'Пример'], env=env,
                                        text=True, timeout=20, preexec_fn=lambda: os.umask(umask))
                self.assertEqual(stat.S_IMODE(db.stat().st_mode), 0o600, oct(umask))
                self.assertEqual(stat.S_IMODE(db.parent.stat().st_mode), 0o700, oct(umask))

    @unittest.skipUnless(os.name == 'posix', 'permission mode check requires POSIX')
    def test_existing_database_permissions_are_never_changed(self):
        # An existing installation (shared group access, deliberate 0644) must stay as the user set it.
        self.cli('init')
        db = Path(self.db)
        db.parent.chmod(0o755)
        db.chmod(0o644)
        subprocess.check_output([sys.executable, ENGINE, 'init'], env=self.env, text=True,
                                timeout=20, preexec_fn=lambda: os.umask(0o022))
        self.assertEqual(stat.S_IMODE(db.stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(db.parent.stat().st_mode), 0o755)

    def test_reminder_labels_are_profile_local(self):
        other = dict(self.env, HERMES_HOME=str(self.profile.parent / 'other-profile'))
        for env in (self.env, other):
            self.cli('add', '--once', '--start', '2000-01-01', '--title', '日本語', env=env)
        self.cli('defaults', '--reminder-heading', 'Напоминания', '--completion-label', 'Завершить')
        args = ('--now', '2000-01-01T10:00:00Z', 'tick')
        self.assertEqual(self.cli(*args, env=other), 'Personal task reminders\n• [001] 日本語\n  Complete: `complete 001`\n')
        self.assertEqual(self.cli(*args), 'Напоминания\n• [001] 日本語\n  Завершить: `complete 001`\n')

    def test_cron_entry_reads_own_profile_and_claims_only_once(self):
        skill = self.profile / 'skills/productivity/local-personal-tasks'
        (skill/'scripts').mkdir(parents=True)
        (skill/'assets/cron').mkdir(parents=True)
        shutil.copy2(ENGINE, skill/'scripts'); shutil.copy2(SETUP, skill/'scripts'); shutil.copy2(ENTRY, skill/'assets/cron')
        subprocess.run([sys.executable, skill/'scripts/cron_layout.py', 'install'], env=self.env, check=True, capture_output=True)
        launcher = self.profile / 'scripts/local-personal-tasks/cron/local_task_reminders.py'
        self.cli('--db', str(self.db), 'add', '--once', '--start', '2000-01-01', '--title', 'Portable example', '--timezone', 'UTC', '--reminder-time', '00:00')
        other = self.profile.parent / 'other-profile'
        env = dict(self.env, HERMES_HOME=str(other))
        def fire():
            return subprocess.check_output([sys.executable, launcher], cwd=self.profile.parent, env=env, text=True, timeout=20)
        self.cli('defaults', '--reminder-heading', 'Личные задачи', '--completion-label', 'Готово')
        self.assertEqual(fire(), 'Личные задачи\n• [001] Portable example\n  Готово: `complete 001`\n')
        self.assertEqual(fire(), '')
        self.assertFalse(other.exists())
        with closing(sqlite3.connect(self.db)) as con:
            self.assertEqual(con.execute('SELECT count(*) FROM reminder_claims').fetchone()[0], 1)
