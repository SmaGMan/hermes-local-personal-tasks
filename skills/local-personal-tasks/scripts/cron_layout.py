#!/usr/bin/env python3
"""Install, check or restore the profile's cron wrapper for personal task reminders."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

SKILL = Path(__file__).absolute().parent.parent
NAME = 'local-personal-tasks'
ENTRY = 'local_task_reminders.py'
ENGINE = 'task_registry.py'


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_atomic(path, data):
    fd, temp = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def layout(mode):
    home = Path(os.environ.get('HERMES_HOME') or Path.home() / '.hermes').expanduser().resolve()
    root = home / 'scripts'
    namespace = root / NAME
    dest = namespace / 'cron'
    manifest = namespace / '.installed-sha256.json'
    canonical = home / 'skills/productivity' / NAME
    require(canonical.parent.resolve() == canonical.parent, f'Redirected skills category: {canonical.parent}')
    # The profile owner may link this one directory to a trusted checkout. Pin its
    # resolved root for this operation, never infer a checkout from cwd or a fallback.
    package = canonical.resolve(strict=True)
    require(SKILL in (canonical, package) and package.is_dir(), f'Run the installed copy in {canonical}.')
    engine = package / 'scripts' / ENGINE
    source = package / 'assets/cron' / ENTRY
    link = package / 'scripts/cron'
    for p in (engine, source, package / 'scripts/cron_layout.py'):
        require(p.is_file() and p.resolve() == p, f'Missing or redirected package file: {p}')
    # Validate that the engine is readable Python, without importing it or opening SQLite.
    compile(engine.read_bytes(), str(engine), 'exec')
    data = source.read_bytes()
    compile(data, str(source), 'exec')
    want = {ENTRY: digest(data)}
    for directory in (root, namespace, dest):
        require(not directory.is_symlink() and (not directory.exists() or directory.is_dir()), f'Expected real directory: {directory}')
    require(not manifest.is_symlink() and (not manifest.exists() or manifest.is_file()), f'Invalid manifest: {manifest}')
    old = json.loads(manifest.read_text()) if manifest.exists() else {}
    require(isinstance(old, dict) and (not old or set(old) in ({ENTRY}, {ENTRY, ENGINE})) and all(isinstance(v, str) and len(v) == 64 for v in old.values()), 'Invalid installation manifest.')
    legacy = ENGINE in old
    allowed = {ENTRY, ENGINE} if legacy else {ENTRY}
    if dest.exists():
        require(not ({p.name for p in dest.iterdir()} - allowed), f'Unexpected content in {dest}; inspect manually.')
    if os.path.lexists(link):
        require(legacy and link.is_symlink() and link.resolve() == dest, f'Unmanaged link or directory: {link}')
    if legacy:
        require(mode == 'install', 'Legacy layout detected; run install to migrate.')
    entry = dest / ENTRY
    obsolete = dest / ENGINE
    for p in (entry, obsolete):
        require(not p.is_symlink() and (not p.exists() or p.is_file()), f'Expected regular file: {p}')
    if obsolete.exists():
        require(legacy and digest(obsolete.read_bytes()) == old[ENGINE], f'Edited legacy engine, not removed: {obsolete}')
    have = digest(entry.read_bytes()) if entry.exists() else None
    if mode == 'check':
        require(have == want[ENTRY] and old == want, 'Wrapper missing, changed or not registered; inspect and run repair/install.')
    else:
        if mode == 'repair':
            require(not old or old == want, 'Wrapper release changed or layout is legacy. Use install.')
            require(have is None or have == want[ENTRY], 'Changed wrapper; not overwritten by repair.')
        require(have is None or have == want[ENTRY] or have == old.get(ENTRY), f'Unmanaged or edited wrapper, not overwritten: {entry}')
        dest.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Preflight all conflicts first. Publish the new entry before retiring the old dependency.
        if have != want[ENTRY]:
            write_atomic(entry, data)
        if legacy:
            if link.is_symlink():
                link.unlink()
            obsolete.unlink(missing_ok=True)
        if old != want:
            write_atomic(manifest, (json.dumps(want, sort_keys=True) + '\n').encode())
    print(f'{mode}: OK — {entry} -> {engine}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['install', 'check', 'repair'])
    try:
        layout(parser.parse_args().mode)
    except (OSError, ValueError, RuntimeError, SyntaxError) as exc:
        parser.exit(1, f'Error: {exc}\n')
