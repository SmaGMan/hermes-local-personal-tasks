"""Exercise the post-install layout only in disposable Hermes profiles."""
import hashlib
import json
import os
from pathlib import Path

from skill_paths import SKILL_ROOT
import shutil
import subprocess
import sys
import tempfile
import unittest

SLOT = 'local-personal-tasks/cron'
ENTRY = 'local_task_reminders.py'
ENGINE = 'task_registry.py'

class LayoutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / 'profile'
        self.skill = self.home / 'skills/productivity/local-personal-tasks'
        self.link = self.skill / 'scripts/cron'
        self.dest = self.home / 'scripts' / SLOT
        shutil.copytree(SKILL_ROOT, self.skill, ignore=self.ignore)
        self.assertTrue((self.skill / 'scripts/cron_layout.py').is_file(), 'missing post-install and maintenance CLI')

    @staticmethod
    def ignore(path, names):
        return {'__pycache__', '.git', '.work'} | ({'cron'} if Path(path) == SKILL_ROOT / 'scripts' else set())

    def call(self, cmd, ok=True):
        result = subprocess.run([sys.executable, '-B', self.skill/'scripts/cron_layout.py', cmd], capture_output=True, text=True, env=dict(os.environ, HERMES_HOME=str(self.home)))
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)

    def test_single_file_readonly_check_idempotent_install_and_repair(self):
        self.call('check', False); self.assertFalse(self.dest.exists())
        self.call('install'); self.call('check'); entry=self.dest/ENTRY
        self.assertEqual({p.name for p in self.dest.iterdir()}, {ENTRY}); self.assertFalse(entry.is_symlink()); self.assertFalse(os.path.lexists(self.link))
        mtime=entry.stat().st_mtime_ns; self.call('install'); self.call('repair'); self.assertEqual(entry.stat().st_mtime_ns,mtime)
        entry.unlink();self.call('check',False);self.assertFalse(entry.exists());self.call('repair');self.call('check');self.assertEqual(entry.read_bytes(),(self.skill/'assets/cron'/ENTRY).read_bytes());self.assertFalse((self.home/'local-personal-tasks').exists())

    def legacy(self, edited=False):
        self.dest.mkdir(parents=True); old={ENTRY:b'# old entry',ENGINE:b'# old engine'}
        for n,b in old.items(): (self.dest/n).write_bytes(b)
        manifest={n:hashlib.sha256(b).hexdigest() for n,b in old.items()}; (self.dest.parent/'.installed-sha256.json').write_text(json.dumps(manifest));self.link.symlink_to(self.dest,target_is_directory=True)
        if edited:(self.dest/ENGINE).write_text('custom')

    def test_migrate_only_managed_legacy_files(self):
        self.legacy();self.call('check',False);self.call('repair',False);self.assertTrue(self.link.is_symlink());self.call('install');self.call('check');self.assertFalse(os.path.lexists(self.link));self.assertEqual({x.name for x in self.dest.iterdir()},{ENTRY});self.assertEqual(set(json.loads((self.dest.parent/'.installed-sha256.json').read_text())),{ENTRY})

    def test_edited_legacy_engine_aborts_migration_before_changes(self):
        self.legacy(True);self.call('install', False);self.assertEqual((self.dest/ENGINE).read_text(),'custom');self.assertEqual((self.dest/ENTRY).read_bytes(),b'# old entry');self.assertTrue(self.link.is_symlink())

    def test_preserve_directory_and_refuse_foreign_files(self):
        self.link.mkdir();(self.link/'mine').touch();self.call('install',False);self.assertFalse(self.dest.exists());self.assertTrue((self.link/'mine').exists());(self.link/'mine').unlink();self.link.rmdir();self.dest.mkdir(parents=True);(self.dest/ENGINE).write_text('custom');self.call('install',False);self.assertEqual((self.dest/ENGINE).read_text(),'custom')

    def test_refuse_symlinked_runtime_parent(self):
        other=self.home/'other';other.mkdir();scripts=self.home/'scripts';scripts.mkdir();(scripts/'local-personal-tasks').symlink_to(other,target_is_directory=True);self.call('install',False);self.assertFalse(any(other.iterdir()))

    def test_unknown_link_and_locally_modified_entry_not_overwritten(self):
        self.call('install');self.link.symlink_to(self.home/'missing');self.call('repair',False);self.call('install',False);self.assertEqual(self.link.readlink(),self.home/'missing');self.link.unlink();entry=self.dest/ENTRY;entry.write_text('custom');self.call('repair',False);self.call('install',False);self.assertEqual(entry.read_text(),'custom')

    def test_updated_engine_is_used_without_reinstall(self):
        self.call('install');engine=self.skill/'scripts'/ENGINE;engine.write_text("print('updated engine')\n");self.call('check');r=subprocess.run([sys.executable,'-B',self.dest/ENTRY],text=True,capture_output=True,check=True);self.assertEqual(r.stdout,'updated engine\n');self.assertFalse((self.dest/ENGINE).exists());self.assertFalse((self.home/'local-personal-tasks').exists())

    def test_missing_engine_fails_without_fallback_and_without_db_write(self):
        self.call('install');(self.skill/'scripts'/ENGINE).unlink();self.call('check',False);self.call('repair',False);r=subprocess.run([sys.executable,'-B',self.dest/ENTRY],capture_output=True,timeout=10);self.assertNotEqual(r.returncode,0);self.assertTrue(r.stderr);self.assertFalse((self.home/'local-personal-tasks').exists())

    def test_updated_wrapper_requires_explicit_install(self):
        self.call('install');p=self.skill/'assets/cron'/ENTRY;p.write_text(p.read_text()+'\n# release update\n');self.call('check',False);self.call('repair',False);self.call('install');self.call('check');self.assertEqual(p.read_bytes(),(self.dest/ENTRY).read_bytes())
