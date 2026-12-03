"""The profile may select a checkout at the skill root, never at its children."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from skill_paths import SKILL_ROOT

NAME = 'local-personal-tasks'
ENTRY = 'local_task_reminders.py'


class LinkedInstallationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / 'profile'
        self.source = self.base / 'checkout with spaces' / 'package'
        shutil.copytree(SKILL_ROOT, self.source)
        self.skill = self.home / 'skills' / 'productivity' / NAME
        self.skill.parent.mkdir(parents=True)
        self.skill.symlink_to(os.path.relpath(self.source, self.skill.parent), target_is_directory=True)
        self.entry = self.home / 'scripts' / NAME / 'cron' / ENTRY
        self.db = self.home / NAME / 'tasks.sqlite3'

    def invoke(self, script, *args, ok=True, env_home=None):
        result = subprocess.run([sys.executable, '-B', script, *args], cwd=self.base,
                                env=dict(os.environ, HOME=str(self.base), HERMES_HOME=str(env_home or self.home)),
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)
        return result.stdout

    def maintenance(self, mode, ok=True):
        return self.invoke(self.skill / 'scripts/cron_layout.py', mode, ok=ok)

    def copy_entry(self):
        self.entry.parent.mkdir(parents=True)
        shutil.copy2(self.source / 'assets/cron' / ENTRY, self.entry)

    def test_install_check_and_repair_linked_root(self):
        self.maintenance('install')
        self.maintenance('check')
        self.entry.unlink()
        self.maintenance('repair')
        self.maintenance('check')
        self.assertFalse(self.entry.is_symlink())
        self.assertEqual(self.entry.read_bytes(), (self.source / 'assets/cron' / ENTRY).read_bytes())
        self.assertFalse(self.db.exists())

    def test_wrapper_uses_linked_source_and_own_profile_database(self):
        self.copy_entry()
        self.invoke(self.skill / 'scripts/task_registry.py', 'add', '--once', '--start', '2000-01-01',
                    '--title', 'Linked profile test', '--timezone', 'UTC', '--reminder-time', '00:00')
        other = self.base / 'other-profile'
        self.assertIn('Linked profile test', self.invoke(self.entry, env_home=other))
        self.assertEqual(self.invoke(self.entry, env_home=other), '')
        self.assertTrue(self.db.is_file())
        self.assertFalse(other.exists())

    def test_maintenance_and_wrapper_reject_internal_engine_link(self):
        self.copy_entry()
        engine = self.source / 'scripts/task_registry.py'
        real = engine.with_name('saved.py')
        engine.rename(real)
        engine.symlink_to(real)
        self.maintenance('install', ok=False)
        self.invoke(self.entry, ok=False)
        self.assertFalse(self.db.exists())

    def test_maintenance_and_wrapper_reject_link_instead_of_scripts(self):
        self.copy_entry()
        scripts = self.source / 'scripts'
        moved = self.base / 'moved-scripts'
        scripts.rename(moved)
        scripts.symlink_to(moved, target_is_directory=True)
        self.maintenance('install', ok=False)
        self.invoke(self.entry, ok=False)
        self.assertFalse(self.db.exists())

    def test_template_must_be_a_regular_file_in_the_package(self):
        template = self.source / 'assets/cron' / ENTRY
        real = self.base / ENTRY
        template.rename(real)
        template.symlink_to(real)
        self.maintenance('install', ok=False)
        self.assertFalse(self.entry.exists())

    def test_category_directory_cannot_redirect_the_whole_profile(self):
        self.copy_entry()
        cat = self.skill.parent
        alternate = cat.with_name('other-category')
        cat.rename(alternate)
        cat.symlink_to(alternate, target_is_directory=True)
        self.maintenance('install', ok=False)
        self.invoke(self.entry, ok=False)
        self.assertFalse(self.db.exists())

    def test_broken_root_has_no_fallback(self):
        self.copy_entry()
        self.skill.unlink()
        self.skill.symlink_to(self.base / 'missing', target_is_directory=True)
        self.invoke(self.entry, ok=False)
        self.assertFalse(self.db.exists())
