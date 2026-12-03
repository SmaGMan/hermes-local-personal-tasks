#!/usr/bin/env python3
"""Local personal task registry. Python standard library only."""
import argparse
import calendar
from contextlib import closing
import json
import sqlite3
import re
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def parse_date(value):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('Дата должна иметь формат YYYY-MM-DD')
    return date.fromisoformat(value)


def parse_now(value):
    now = datetime.fromisoformat(value) if value else datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('--now требует ISO-8601 дату-время с часовым поясом')
    return now.astimezone(timezone.utc)


def validate_time(value):
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise ValueError('Время напоминания должно иметь формат HH:MM (00:00–23:59)')


def validate_add(args):
    parse_date(args.start)
    ZoneInfo(args.timezone)
    validate_time(args.reminder_time)
    if not args.title.strip():
        raise ValueError('Название задачи не может быть пустым')
    if args.monthly_day is not None and not 1 <= args.monthly_day <= 31:
        raise ValueError('День месяца должен быть от 1 до 31')
    if args.weekly_day is not None and not 1 <= args.weekly_day <= 7:
        raise ValueError('День недели должен быть от 1 (понедельник) до 7 (воскресенье)')
    if args.every_days is not None and args.every_days < 1:
        raise ValueError('Интервал дней должен быть положительным целым числом')
    if args.source_url:
        url = urlparse(args.source_url)
        if url.scheme != 'https' or url.netloc != 'trello.com' or not url.path.startswith('/c/'):
            raise ValueError('Источник должен быть HTTPS URL карточки trello.com/c/...')

DEFAULT_SETTINGS = {'timezone': 'UTC', 'reminder_times': ['09:00']}


def parse_times(value):
    values = value.split(',') if isinstance(value, str) else value
    if not isinstance(values, list) or not values:
        raise ValueError('Нужен непустой список времён HH:MM через запятую')
    for item in values:
        validate_time(item)
    if len(set(values)) != len(values):
        raise ValueError('Времена напоминаний не должны повторяться')
    return sorted(values)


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
    target TEXT NOT NULL DEFAULT 'synthetic-route',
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
    if task['kind'] != 'monthly':
        raise ValueError('Неизвестный тип повторения: ' + task['kind'])
    year, month = start.year, start.month
    while (year, month) <= (today.year, today.month):
        key = date(year, month, min(task['monthly_day'], calendar.monthrange(year, month)[1]))
        if start <= key <= today:
            yield key.isoformat()
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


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
        for key in occurrence_dates(task, local.date()):
            stored = con.execute('SELECT * FROM occurrences WHERE task_id=? AND occurrence=?', (task['id'], key)).fetchone()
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

def materialize(con, now):
    for record in con.execute("SELECT * FROM tasks WHERE state != 'archived'"):
        task = dict(record)
        today = now.astimezone(ZoneInfo(task['timezone'])).date()
        for key in occurrence_dates(task, today):
            con.execute('INSERT OR IGNORE INTO occurrences(task_id,occurrence) VALUES (?,?)', (task['id'], key))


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
    lines = ['Напоминание о личных задачах · synthetic-route']
    for row in rows:
        lines.append(f"• [{row['task_id']}] {row['title']} — экземпляр {row['occurrence']}")
        lines.append(f"  Для завершения: `complete {row['task_id']} {row['occurrence']}`")
    return '\n'.join(lines)

def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))

def record_event(con, task_id, key, action, now, detail=None):
    con.execute('INSERT INTO events(task_id,occurrence,action,at,detail) VALUES (?,?,?,?,?)',
                (task_id, key, action, now.isoformat(), detail))


def require_occurrence(con, task_id, key, now):
    task = get_task(con, task_id)
    parse_date(key)
    today = now.astimezone(ZoneInfo(task['timezone'])).date()
    if key not in occurrence_dates(task, today):
        raise ValueError('Экземпляр не активирован или не соответствует расписанию: ' + key)
    materialize(con, now)
    row = con.execute('SELECT * FROM occurrences WHERE task_id=? AND occurrence=?', (task_id, key)).fetchone()
    if row is None:
        raise ValueError('Экземпляр архивной задачи не существует')
    return dict(row)


def complete(con, task_id, key, now):
    row = require_occurrence(con, task_id, key, now)
    if row['status'] != 'completed':
        con.execute("UPDATE occurrences SET status='completed',completed_at=?,snooze_until=NULL WHERE task_id=? AND occurrence=?",
                    (now.isoformat(), task_id, key))
        record_event(con, task_id, key, 'complete', now)
    return dict(con.execute('SELECT * FROM occurrences WHERE task_id=? AND occurrence=?', (task_id, key)).fetchone())


def snooze(con, task_id, key, until, now):
    task = get_task(con, task_id)
    if parse_date(until) <= now.astimezone(ZoneInfo(task['timezone'])).date():
        raise ValueError('Отложить можно только до будущей локальной даты')
    row = require_occurrence(con, task_id, key, now)
    if row['status'] == 'completed':
        raise ValueError('Завершённый экземпляр нельзя отложить')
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
        raise ValueError('Для edit укажите --title и/или --reminder-time/--reminder-times')
    if args.title is not None:
        if not args.title.strip():
            raise ValueError('Название задачи не может быть пустым')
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
    state = {'pause': 'paused', 'resume': 'active', 'archive': 'archived'}[command]
    if task['state'] == 'archived' and command != 'archive':
        raise ValueError('Архивную задачу нельзя возобновить или поставить на паузу')
    if state != task['state']:
        materialize(con, now)
        con.execute('UPDATE tasks SET state=? WHERE id=?', (state, task_id))
        record_event(con, task_id, None, command, now)
    return get_task(con, task_id)


def get_task(con, task_id):
    task = con.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
    if task is None:
        raise ValueError('Задача не найдена: ' + task_id)
    result = dict(task)
    result['reminder_times'] = json.loads(result['reminder_times']) if result.get('reminder_times') else [result['reminder_time']]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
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
    mode = add.add_mutually_exclusive_group(required=True)
    mode.add_argument('--once', action='store_true')
    mode.add_argument('--monthly-day', type=int)
    mode.add_argument('--weekly-day', type=int, help='1=понедельник … 7=воскресенье')
    mode.add_argument('--every-days', type=int, help='каждые N календарных дней от --start, N >= 1')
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
    comp.add_argument('occurrence')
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
    for name in ('pause', 'resume', 'archive'):
        action = sub.add_parser(name)
        action.add_argument('task_id')
    args = parser.parse_args()
    try:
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
        Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(args.db, timeout=10)) as con, con:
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
                emit({'database': args.db, 'initialized': True})
            elif args.command == 'defaults':
                for key in ('timezone', 'reminder_times'):
                    value = getattr(args, key)
                    if value is not None:
                        con.execute('UPDATE settings SET value=? WHERE key=?', (json.dumps(value), key))
                emit(get_defaults(con))
            elif args.command == 'add':
                kind = 'once' if args.once else ('weekly' if args.weekly_day is not None else ('interval' if args.every_days is not None else 'monthly'))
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
            elif args.command in ('pause', 'resume', 'archive'):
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
        parser.exit(2, 'Ошибка: ' + str(exc) + '\n')

if __name__ == '__main__':
    main()
