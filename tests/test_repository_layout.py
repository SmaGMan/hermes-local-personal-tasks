"""The GitHub install subtree must work without the rest of the checkout."""
from pathlib import Path
import re
import unittest

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / 'skills' / 'local-personal-tasks'


class RepositoryLayoutTests(unittest.TestCase):
    def test_self_contained_skill_and_external_tests(self):
        for name in ('SKILL.md', 'scripts/task_registry.py', 'scripts/cron_layout.py',
                     'assets/cron/local_task_reminders.py', 'references/setup.md'):
            self.assertTrue((SKILL / name).is_file(), name)
        self.assertFalse((SKILL / 'tests').exists())
        for name in ('SKILL.md', 'scripts', 'assets', 'references'):
            self.assertFalse((REPO / name).exists(), name)
        for doc in SKILL.rglob('*.md'):
            for link in re.findall(r'\[[^\]]+\]\(([^()\s]+)\)', doc.read_text(encoding='utf-8')):
                if '://' in link or link.startswith('#'):
                    continue
                dest = (doc.parent / link.split('#')[0]).resolve()
                self.assertTrue(dest.is_relative_to(SKILL) and dest.is_file(), (doc.name, link))
