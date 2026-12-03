"""Locate the installable skill in a source checkout, never in the active profile."""
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1] / "skills" / "local-personal-tasks"
