#!/usr/bin/env python3
"""Track personal tasks, record completions, and manage reminders."""
import argparse
import calendar
from contextlib import closing, suppress
import json
import os
import sqlite3
import re
import unicodedata
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def parse_date(value):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('Date must use the YYYY-MM-DD format')
    return date.fromisoformat(value)


def parse_now(value):
    now = datetime.fromisoformat(value) if value else datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('--now requires an ISO-8601 date and time with a time zone')
    return now.astimezone(timezone.utc)


def validate_time(value):
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise ValueError('Reminder time must use HH:MM (00:00–23:59)')


def validate_add(args):
    parse_date(args.start)
    ZoneInfo(args.timezone)
    validate_time(args.reminder_time)
    if not args.title.strip():
        raise ValueError('Task title must not be blank')
    if args.monthly_day is not None and not 1 <= args.monthly_day <= 31:
        raise ValueError('Day of the month must be between 1 and 31')
    if args.weekly_day is not None and not 1 <= args.weekly_day <= 7:
        raise ValueError('Day of the week must be between 1 (Monday) and 7 (Sunday)')
    if args.every_days is not None and args.every_days < 1:
        raise ValueError('Day interval must be a positive integer')
    if args.after_completion_days is not None and not 1 <= args.after_completion_days <= (date.max - date.min).days:
        raise ValueError('Completion interval is outside the supported range of calendar days')
    if args.every_months is not None and not 1 <= args.every_months <= (date.max.year - date.min.year) * 12 + 11:
        raise ValueError('Month interval must be a positive integer within the supported range')
    if args.source_url:
        url = urlparse(args.source_url)
        if url.scheme != 'https' or url.netloc != 'trello.com' or not url.path.startswith('/c/'):
            raise ValueError('Source must be an HTTPS Trello card URL (trello.com/c/...)')

PROFILE_HOME = Path(os.environ.get('HERMES_HOME') or Path.home() / '.hermes').expanduser()
DEFAULT_DB = str(PROFILE_HOME / 'local-personal-tasks' / 'tasks.sqlite3')
DEFAULT_SETTINGS = {
    'timezone': 'UTC', 'reminder_times': ['09:00'],
    'reminder_heading': 'Personal task reminders', 'completion_label': 'Complete',
}


def parse_times(value):
    values = value.split(',') if isinstance(value, str) else value
    if not isinstance(values, list) or not values:
        raise ValueError('Provide a nonempty, comma-separated list of HH:MM times')
    for item in values:
        validate_time(item)
    if len(set(values)) != len(values):
        raise ValueError('Reminder times must not contain duplicates')
    return sorted(values)


def parse_label(value, option):
    if not value.isprintable() or not value.strip():
        raise ValueError(f'{option} must be a nonblank, printable line of text')
    value = value.strip()
    if option == '--completion-label' and value.endswith((':', '：')):
        raise ValueError(f'{option} must not end with a colon; one is added automatically')
    return value


def get_defaults(con):
    result = dict(DEFAULT_SETTINGS)
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
        for key, value in con.execute('SELECT key,value FROM settings'):
            if key in result:
                result[key] = json.loads(value)
    ZoneInfo(result['timezone'])
    result['reminder_times'] = parse_times(result['reminder_times'])
    return result


SCHEMA = '''
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reminder_slot_claims (
    task_id TEXT NOT NULL,
    occurrence TEXT NOT NULL,
    local_date TEXT NOT NULL,
    slot TEXT NOT NULL,
    claimed_at TEXT NOT NULL,
    PRIMARY KEY(task_id, occurrence, local_date, slot),
    FOREIGN KEY(task_id, occurrence) REFERENCES occurrences(task_id, occurrence)
);
CREATE TABLE IF NOT EXISTS tasks (
    number INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT UNIQUE,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    start TEXT NOT NULL,
    monthly_day INTEGER,
    timezone TEXT NOT NULL,
    reminder_time TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    source_url TEXT,
    notes TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS occurrences (
    task_id TEXT NOT NULL REFERENCES tasks(id),
    occurrence TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    completed_at TEXT,
    snooze_until TEXT,
    PRIMARY KEY(task_id, occurrence)
);
CREATE TABLE IF NOT EXISTS reminder_claims (
    task_id TEXT NOT NULL,
    occurrence TEXT NOT NULL,
    local_date TEXT NOT NULL,
    claimed_at TEXT NOT NULL,
    PRIMARY KEY(task_id, occurrence, local_date),
    FOREIGN KEY(task_id, occurrence) REFERENCES occurrences(task_id, occurrence)
);
CREATE TABLE IF NOT EXISTS events (
    number INTEGER PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id),
    occurrence TEXT,
    action TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT
);
'''


def occurrence_dates(task, today):
    start = parse_date(task['start'])
    if task['kind'] == 'once':
        if start <= today:
            yield start.isoformat()
        return
    if task['kind'] in ('weekly', 'interval'):
        key = start
        if task['kind'] == 'weekly':
            offset = (task['weekly_day'] - start.isoweekday()) % 7
            if offset > (today - start).days:
                return
            key += timedelta(days=offset)
            step = 7
        else:
            step = task['every_days']
        while key <= today:
            yield key.isoformat()
            if step > (today - key).days:
                break
            key += timedelta(days=step)
        return
    if task['kind'] not in ('monthly', 'month_interval'):
        raise ValueError('Unknown recurrence type: ' + task['kind'])
    year, month = start.year, start.month
    month_step = task['every_days'] if task['kind'] == 'month_interval' else 1
    monthly_day = start.day if task['kind'] == 'month_interval' else task['monthly_day']
    while (year, month) <= (today.year, today.month):
        key = date(year, month, min(monthly_day, calendar.monthrange(year, month)[1]))
        if start <= key <= today:
            yield key.isoformat()
        month_index = year * 12 + month - 1 + month_step
        year, month = divmod(month_index, 12)
        month += 1


def current_occurrence(con, task, today):
    if task['state'] in ('stopped', 'archived'):
        return None
    pending = con.execute("SELECT * FROM occurrences WHERE task_id=? AND status='pending' ORDER BY occurrence LIMIT 1", (task['id'],)).fetchone()
    if pending:
        return dict(pending) if pending['occurrence'] <= today.isoformat() else None
    completed = con.execute("SELECT * FROM occurrences WHERE task_id=? AND status='completed' ORDER BY completed_at DESC LIMIT 1", (task['id'],)).fetchone()
    boundary = parse_now(completed['completed_at']).astimezone(ZoneInfo(task['timezone'])).date() if completed else None
    if task['kind'] == 'completion_interval':
        # Add calendar days to the LOCAL completion date, never to its UTC timestamp.
        if boundary is not None and task['every_days'] > (date.max - boundary).days:
            return None  # No representable future activation; do not break other tasks.
        key = boundary + timedelta(days=task['every_days']) if boundary is not None else parse_date(task['start'])
        if key <= today:
            return {'task_id': task['id'], 'occurrence': key.isoformat(), 'status': 'pending', 'completed_at': None, 'snooze_until': None}
        return None
    existing = {r['occurrence']: dict(r) for r in con.execute('SELECT * FROM occurrences WHERE task_id=?', (task['id'],))}
    for key in occurrence_dates(task, today):
        if (key not in existing or (boundary is not None and existing[key]['status'] == 'superseded')) and (boundary is None or parse_date(key) > boundary):
            if key in existing:
                return dict(existing[key], status='pending')
            return {'task_id': task['id'], 'occurrence': key, 'status': 'pending', 'completed_at': None, 'snooze_until': None}
    return None


def due_rows(con, now):
    rows = []
    for record in con.execute("SELECT * FROM tasks WHERE state='active' ORDER BY number"):
        task = dict(record)
        local = now.astimezone(ZoneInfo(task['timezone']))
        times = parse_times(json.loads(task['reminder_times'])) if task.get('reminder_times') else [task['reminder_time']]
        eligible = [t for t in times if t <= local.strftime('%H:%M')]
        if not eligible:
            continue
        slot = eligible[-1]
        current = current_occurrence(con, task, local.date())
        for key in ([current['occurrence']] if current else []):
            stored = current
            if stored and stored['status'] == 'completed':
                continue
            if stored and stored['snooze_until'] and local.date().isoformat() < stored['snooze_until']:
                continue
            if len(times) == 1:
                claimed = con.execute('SELECT 1 FROM reminder_claims WHERE task_id=? AND occurrence=? AND local_date=?',
                                      (task['id'], key, local.date().isoformat())).fetchone()
            else:
                claimed = con.execute('SELECT 1 FROM reminder_slot_claims WHERE task_id=? AND occurrence=? AND local_date=? AND slot=?',
                                      (task['id'], key, local.date().isoformat(), slot)).fetchone()
            if not claimed:
                rows.append({'task_id': task['id'], 'occurrence': key, 'title': task['title'], 'target': task['target'], 'local_date': local.date().isoformat(), 'slot': slot, 'multi_slot': len(times) > 1})
    return rows

def reconcile_pending(con, now):
    for task in con.execute("SELECT id FROM tasks WHERE state IN ('active', 'paused')"):
        pending = list(con.execute("SELECT occurrence FROM occurrences WHERE task_id=? AND status='pending' ORDER BY occurrence", (task['id'],)))
        if len(pending) > 1:
            suppressed = [r['occurrence'] for r in pending[1:]]
            con.executemany("UPDATE occurrences SET status='superseded' WHERE task_id=? AND occurrence=?", [(task['id'], key) for key in suppressed])
            record_event(con, task['id'], pending[0]['occurrence'], 'migrate_single_open', now, json.dumps({'superseded': suppressed}))


def materialize(con, now):
    reconcile_pending(con, now)
    for record in con.execute("SELECT * FROM tasks WHERE state IN ('active', 'paused')"):
        task = dict(record)
        today = now.astimezone(ZoneInfo(task['timezone'])).date()
        current = current_occurrence(con, task, today)
        if current:
            con.execute("INSERT INTO occurrences(task_id,occurrence) VALUES (?,?) ON CONFLICT(task_id,occurrence) DO UPDATE SET status='pending' WHERE status='superseded'", (task['id'], current['occurrence']))


# Hermes cron consumes strings, not separate text and attachment fields. Make
# transport syntax inert before it sees the string; Markdown escaping is too late.
_MEDIA_COLON = re.compile(r'(?<=media):', re.IGNORECASE)
_CONTROL_BRACKET = re.compile(r'\[(?=\[(?:audio_as_voice|as_document)\]\])|(?<=!)\[', re.IGNORECASE)
_IMAGE_ANGLE = re.compile(r'<(?=img\s)', re.IGNORECASE)


def reminder_field(value, *, suffix=''):
    # Keep normal writing systems and emoji joiners; turn line breaks, terminal
    # and bidi controls into spaces rather than letting them restructure the body.
    value = ''.join(' ' if (ch.isspace() or (unicodedata.category(ch) in ('Cc', 'Cf', 'Cs')
                                              and ch not in ('\u200c', '\u200d'))) else ch
                    for ch in value).strip().replace('`', '′')
    # Include the formatter's colon: an otherwise harmless label may end in MEDIA.
    value = _MEDIA_COLON.sub('∶', value + suffix)
    value = _CONTROL_BRACKET.sub('⟦', value)
    # Cron does not treat bare paths as attachments. Keep paths and URL syntax copyable.
    return _IMAGE_ANGLE.sub('‹', value)


def tick(con, now):
    materialize(con, now)
    rows = due_rows(con, now)
    for row in rows:
        if row['multi_slot']:
            con.execute('INSERT INTO reminder_slot_claims VALUES (?,?,?,?,?)',
                        (row['task_id'], row['occurrence'], row['local_date'], row['slot'], now.isoformat()))
        else:
            con.execute('INSERT INTO reminder_claims VALUES (?,?,?,?)',
                        (row['task_id'], row['occurrence'], row['local_date'], now.isoformat()))
    if not rows:
        return ''
    defaults = get_defaults(con)
    heading = reminder_field(defaults['reminder_heading'])
    label = reminder_field(defaults['completion_label'], suffix=':')
    blocks = []
    for row in rows:
        short_id = f"{int(row['task_id'][1:]):03d}"
        title = reminder_field(row['title'])
        blocks.append(f"• [{short_id}] {title}\n  {label} `complete {short_id}`")
    return heading + '\n' + '\n\n'.join(blocks)

def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))

def record_event(con, task_id, key, action, now, detail=None):
    con.execute('INSERT INTO events(task_id,occurrence,action,at,detail) VALUES (?,?,?,?,?)',
                (task_id, key, action, now.isoformat(), detail))


def require_occurrence(con, task_id, key, now):
    task = get_task(con, task_id)
    parse_date(key)
    today = now.astimezone(ZoneInfo(task['timezone'])).date()
    # Completion-relative dates depend on stored completions, not a static calendar.
    # Keep the legacy validation order for all existing schedule kinds.
    if task['kind'] != 'completion_interval' and key not in occurrence_dates(task, today):
        raise ValueError('Occurrence is not active or does not match the schedule: ' + key)
    row = con.execute('SELECT * FROM occurrences WHERE task_id=? AND occurrence=?', (task_id, key)).fetchone()
    if row is not None and row['status'] == 'completed':
        return dict(row)
    current = current_occurrence(con, task, today)
    if current is None or current['occurrence'] != key:
        raise ValueError('Not the current occurrence: ' + key)
    materialize(con, now)
    row = con.execute('SELECT * FROM occurrences WHERE task_id=? AND occurrence=?', (task_id, key)).fetchone()
    if row is None:
        raise ValueError('Occurrence does not exist for the archived task')
    return dict(row)


def complete(con, task_id, key, now):
    if get_task(con, task_id)['state'] == 'stopped':
        raise ValueError('Cannot complete a stopped series')
    if key is None:
        task = get_task(con, task_id)
        today = now.astimezone(ZoneInfo(task['timezone'])).date()
        current = current_occurrence(con, task, today)
        if current:
            key = current['occurrence']
        else:
            recent = con.execute("SELECT * FROM occurrences WHERE task_id=? AND status='completed' ORDER BY completed_at DESC LIMIT 1", (task_id,)).fetchone()
            if recent and parse_now(recent['completed_at']).astimezone(ZoneInfo(task['timezone'])).date() == today:
                return dict(recent)
            raise ValueError('Task has no active occurrence')
    row = require_occurrence(con, task_id, key, now)
    if row['status'] != 'completed':
        con.execute("UPDATE occurrences SET status='completed',completed_at=?,snooze_until=NULL WHERE task_id=? AND occurrence=?",
                    (now.isoformat(), task_id, key))
        record_event(con, task_id, key, 'complete', now)
    return dict(con.execute('SELECT * FROM occurrences WHERE task_id=? AND occurrence=?', (task_id, key)).fetchone())


def snooze(con, task_id, key, until, now):
    task = get_task(con, task_id)
    if parse_date(until) <= now.astimezone(ZoneInfo(task['timezone'])).date():
        raise ValueError('Snooze until a future date in the task time zone')
    row = require_occurrence(con, task_id, key, now)
    if row['status'] == 'completed':
        raise ValueError('Cannot snooze a completed occurrence')
    con.execute('UPDATE occurrences SET snooze_until=? WHERE task_id=? AND occurrence=?', (until, task_id, key))
    record_event(con, task_id, key, 'snooze', now, until)
    return dict(con.execute('SELECT * FROM occurrences WHERE task_id=? AND occurrence=?', (task_id, key)).fetchone())


def history(con, task_id):
    get_task(con, task_id)
    return {
        'occurrences': [dict(row) for row in con.execute('SELECT * FROM occurrences WHERE task_id=? ORDER BY occurrence', (task_id,))],
        'events': [dict(row) for row in con.execute('SELECT * FROM events WHERE task_id=? ORDER BY number', (task_id,))],
        'reminder_claims': [dict(row) for row in con.execute('SELECT * FROM reminder_claims WHERE task_id=? ORDER BY local_date,occurrence', (task_id,))],
        'reminder_slot_claims': [dict(row) for row in con.execute('SELECT * FROM reminder_slot_claims WHERE task_id=? ORDER BY local_date,slot,occurrence', (task_id,))],
    }


def edit_task(con, args, now):
    task = get_task(con, args.task_id)
    if args.title is None and args.reminder_time is None and args.reminder_times is None:
        raise ValueError('For edit, specify --title, --reminder-time, or --reminder-times')
    if args.title is not None:
        if not args.title.strip():
            raise ValueError('Task title must not be blank')
        task['title'] = args.title
    if args.reminder_time is not None:
        validate_time(args.reminder_time)
        task['reminder_time'] = args.reminder_time
        task['reminder_times'] = [args.reminder_time]
    if args.reminder_times is not None:
        task['reminder_times'] = parse_times(args.reminder_times)
        task['reminder_time'] = task['reminder_times'][0]
    con.execute('UPDATE tasks SET title=?,reminder_time=?,reminder_times=? WHERE id=?',
                (task['title'], task['reminder_time'], json.dumps(task['reminder_times']), args.task_id))
    record_event(con, args.task_id, None, 'edit', now, json.dumps({'title': task['title'], 'reminder_times': task['reminder_times']}, ensure_ascii=False))
    return task


def change_state(con, task_id, command, now):
    task = get_task(con, task_id)
    state = {'pause': 'paused', 'resume': 'active', 'archive': 'archived', 'stop': 'stopped'}[command]
    if task['state'] == 'stopped' and command != 'stop':
        raise ValueError('Cannot resume a stopped series or change its state')
    if task['state'] == 'archived' and command != 'archive':
        raise ValueError('Cannot resume or pause an archived task')
    if state != task['state']:
        if command != 'stop':
            materialize(con, now)
        con.execute('UPDATE tasks SET state=? WHERE id=?', (state, task_id))
        record_event(con, task_id, None, command, now)
    return get_task(con, task_id)


def get_task(con, task_id):
    task = con.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
    if task is None:
        raise ValueError('Task not found: ' + task_id)
    result = dict(task)
    result['reminder_times'] = json.loads(result['reminder_times']) if result.get('reminder_times') else [result['reminder_time']]
    return result


def _make_private(path, mode):
    """Best-effort owner-only permissions for newly created data.

    Ignores filesystems without POSIX modes (Windows, some mounts); an existing
    installation is never chmod'ed, only paths created by this run.
    """
    with suppress(OSError):
        os.chmod(path, mode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=DEFAULT_DB)
    parser.add_argument('--now')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('init')
    add = sub.add_parser('add')
    for name in ('title', 'start'):
        add.add_argument('--' + name, required=True)
    add.add_argument('--timezone')
    times = add.add_mutually_exclusive_group()
    times.add_argument('--reminder-time')
    times.add_argument('--reminder-times')
    defaults_parser = sub.add_parser('defaults')
    defaults_parser.add_argument('--timezone')
    defaults_parser.add_argument('--reminder-times')
    defaults_parser.add_argument('--reminder-heading', help='Heading for this profile’s reminders')
    defaults_parser.add_argument('--completion-label', help='Label before the complete command (without a trailing colon)')
    mode = add.add_mutually_exclusive_group(required=True)
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--monthly-day', type=int)
    mode.add_argument('--weekly-day', type=int, help='1=Monday through 7=Sunday')
    mode.add_argument('--every-days', type=int, help='every N calendar days from --start, N >= 1')
    mode.add_argument('--after-completion-days', type=int, help='N local calendar days after completion, N >= 1; first occurrence on --start')
    mode.add_argument('--every-months', type=int, help='every N calendar months from --start, keeping its day of the month, N >= 1')
    add.add_argument('--source-url')
    add.add_argument('--notes', default='')
    sub.add_parser('list')
    sub.add_parser('due')
    sub.add_parser('tick')
    show = sub.add_parser('show')
    show.add_argument('task_id')
    hist = sub.add_parser('history')
    hist.add_argument('task_id')
    comp = sub.add_parser('complete')
    comp.add_argument('task_id')
    comp.add_argument('occurrence', nargs='?')
    sno = sub.add_parser('snooze')
    sno.add_argument('task_id')
    sno.add_argument('occurrence')
    sno.add_argument('--until', required=True)
    edit = sub.add_parser('edit')
    edit.add_argument('task_id')
    edit.add_argument('--title')
    edit_times = edit.add_mutually_exclusive_group()
    edit_times.add_argument('--reminder-time')
    edit_times.add_argument('--reminder-times')
    for name in ('pause', 'resume', 'archive', 'stop'):
        action = sub.add_parser(name)
        action.add_argument('task_id')
    args = parser.parse_args()
    try:
        if hasattr(args, 'task_id') and re.fullmatch(r'[0-9]{1,9}', args.task_id):
            args.task_id = f't{int(args.task_id):06d}'
        now = parse_now(args.now)
        if args.command == 'add':
            defaults = dict(DEFAULT_SETTINGS)
            if Path(args.db).is_file():
                with closing(sqlite3.connect(Path(args.db).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as existing:
                    defaults = get_defaults(existing)
            args.timezone = args.timezone if args.timezone is not None else defaults['timezone']
            selected_times = args.reminder_times if args.reminder_times is not None else ([args.reminder_time] if args.reminder_time is not None else defaults['reminder_times'])
            args.reminder_times = parse_times(selected_times)
            args.reminder_time = args.reminder_times[0]
            validate_add(args)
        if args.command == 'defaults':
            if args.reminder_heading is not None:
                args.reminder_heading = parse_label(args.reminder_heading, '--reminder-heading')
            if args.completion_label is not None:
                args.completion_label = parse_label(args.completion_label, '--completion-label')
            if args.timezone is not None:
                ZoneInfo(args.timezone)
            if args.reminder_times is not None:
                args.reminder_times = parse_times(args.reminder_times)
        if args.command == 'due':
            with closing(sqlite3.connect(Path(args.db).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)) as con:
                con.row_factory = sqlite3.Row
                con.execute('BEGIN')
                emit(due_rows(con, now))
            return
        db_path = Path(args.db)
        data_dir_is_new = not db_path.parent.is_dir()
        db_is_new = not db_path.exists()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(args.db, timeout=10)) as con, con:
            # Personal data is private by default: a new data directory gets 0700 and
            # a new database 0600, independent of the process umask. Paths that
            # already existed keep the permissions the user chose.
            if data_dir_is_new:
                _make_private(db_path.parent, 0o700)
            if db_is_new:
                _make_private(db_path, 0o600)
            con.row_factory = sqlite3.Row
            con.execute('PRAGMA busy_timeout=10000')
            con.execute('PRAGMA journal_mode=DELETE')
            con.executescript(SCHEMA)
            con.execute('PRAGMA foreign_keys=ON')
            con.execute('BEGIN IMMEDIATE')
            if 'reminder_times' not in {r[1] for r in con.execute('PRAGMA table_info(tasks)')}:
                con.execute('ALTER TABLE tasks ADD COLUMN reminder_times TEXT')
            for column in ('weekly_day', 'every_days'):
                if column not in {r[1] for r in con.execute('PRAGMA table_info(tasks)')}:
                    con.execute(f'ALTER TABLE tasks ADD COLUMN {column} INTEGER')
            for key, value in DEFAULT_SETTINGS.items():
                con.execute('INSERT OR IGNORE INTO settings(key,value) VALUES (?,?)', (key, json.dumps(value)))
            reminder = None
            if args.command == 'init':
                reconcile_pending(con, now)
                emit({'database': args.db, 'initialized': True})
            elif args.command == 'defaults':
                for key in DEFAULT_SETTINGS:
                    value = getattr(args, key)
                    if value is not None:
                        con.execute('UPDATE settings SET value=? WHERE key=?', (json.dumps(value), key))
                emit(get_defaults(con))
            elif args.command == 'add':
                kind = 'once' if args.once else ('weekly' if args.weekly_day is not None else ('interval' if args.every_days is not None else ('month_interval' if args.every_months is not None else 'monthly')))
                if args.after_completion_days is not None:
                    kind = 'completion_interval'
                    args.every_days = args.after_completion_days
                if args.every_months is not None:
                    args.monthly_day = parse_date(args.start).day
                    args.every_days = args.every_months
                cur = con.execute('INSERT INTO tasks (title,kind,start,monthly_day,timezone,reminder_time,source_url,notes,weekly_day,every_days) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (args.title, kind, args.start, args.monthly_day, args.timezone, args.reminder_time, args.source_url, args.notes, args.weekly_day, args.every_days))
                task_id = f't{cur.lastrowid:06d}'
                con.execute('UPDATE tasks SET id=? WHERE number=?', (task_id, cur.lastrowid))
                con.execute('UPDATE tasks SET reminder_times=? WHERE id=?', (json.dumps(args.reminder_times), task_id))
                emit(get_task(con, task_id))
            elif args.command == 'tick':
                reminder = tick(con, now)
            elif args.command == 'complete':
                emit(complete(con, args.task_id, args.occurrence, now))
            elif args.command == 'history':
                emit(history(con, args.task_id))
            elif args.command == 'snooze':
                emit(snooze(con, args.task_id, args.occurrence, args.until, now))
            elif args.command in ('pause', 'resume', 'archive', 'stop'):
                emit(change_state(con, args.task_id, args.command, now))
            elif args.command == 'edit':
                emit(edit_task(con, args, now))
            elif args.command == 'list':
                emit([get_task(con, row[0]) for row in con.execute('SELECT id FROM tasks ORDER BY number')])
            else:
                emit(get_task(con, args.task_id))
        if reminder:
            print(reminder)
    except (ValueError, ZoneInfoNotFoundError, sqlite3.Error, OSError) as exc:
        parser.exit(2, 'Error: ' + str(exc) + '\n')

if __name__ == '__main__':
    main()
