"""Run the registry tick for the profile that owns this deployed cron entry."""
from pathlib import Path
import runpy
import sys

if __name__ == '__main__':
    runtime = Path(__file__).resolve().parent
    if runtime.parts[-3:] != ('scripts', 'local-personal-tasks', 'cron'):
        raise SystemExit('Not a deployed cron entry. Run scripts/cron_layout.py install first.')
    profile = runtime.parents[2]
    # Only the skill root may point at a trusted checkout. Use that resolved root
    # for the whole run; the database always belongs to the profile of this entry.
    category = profile / 'skills/productivity'
    if category.resolve() != category:
        raise SystemExit(f'Redirected skills category: {category}')
    skill = category / 'local-personal-tasks'
    try:
        package = skill.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f'Missing or invalid installed skill: {skill}') from exc
    target = package / 'scripts/task_registry.py'
    if not target.is_file() or target.resolve() != target:
        raise SystemExit(f'Missing or redirected skill engine: {target}')
    engine = str(target)
    sys.argv = [engine, '--db', str(profile / 'local-personal-tasks/tasks.sqlite3'), 'tick']
    runpy.run_path(engine, run_name='__main__')
