#!/usr/bin/env python3
"""Nosi Tempo: local task manager and time tracker for AI agents.

Stdlib only. Data lives in SQLite at $NOSI_TEMPO_DB or ~/.nosi-tempo/tempo.db.
Every command prints plain text; add --json before the command for machine output.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tempo_parse import RX_PRIORITY, next_due, parse_duration, parse_task  # noqa: E402

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 4,
    due_date TEXT,
    due_time TEXT,
    recur TEXT,
    done_at INTEGER,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    stopped_at INTEGER
);
-- only one running timer, enforced by the database
CREATE UNIQUE INDEX IF NOT EXISTS entries_running ON entries((1)) WHERE stopped_at IS NULL;
"""

TASK_SQL = """
SELECT t.id, t.title, t.priority, t.due_date, t.due_time, t.recur, t.done_at, p.name AS project,
       COALESCE((SELECT SUM(COALESCE(e.stopped_at, :now) - e.started_at)
                 FROM entries e WHERE e.task_id = t.id), 0) AS tracked
FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
"""


MSG = {
    "en": {
        "task_missing": "No task #{id}.", "h_m": "{h} h {m} min", "h": "{h} h", "m": "{m} min", "lt1": "under 1 min",
        "zero": "0 min", "yesterday": "yesterday", "today": "today", "tomorrow": "tomorrow", "overdue": "overdue: ",
        "added": "Added: ", "empty": "Nothing here.", "moved": "Moved: ", "completed": "Done: ", "reopened": "Reopened: ",
        "nothing_to_edit": "Nothing to change: give a date, time, #project, !priority or --rename.",
        "updated": "Updated: ", "deleted": "Deleted: ", "need_title": "Give a title or --task ID.",
        "started": "Timer started: {title}", "stopped_prev": "Stopped “{title}” ({d}).", "no_timer": "No timer running.",
        "stopped": "Stopped “{title}”: {d}.", "running": "Timer running: {title}{proj}, {d}.",
        "no_duration": "No duration found. Example: log 45m code review #work", "untitled": "Untitled",
        "logged": "Logged {d}: {title}", "no_project": "no project", "report": "Report for {n} days: {d}",
        "projects": "Projects:", "days": "Days:", "tasks": "Tasks:", "no_projects": "No projects yet.",
        "v_today": "Today (with overdue)", "v_upcoming": "Next {n} days", "v_inbox": "Inbox", "v_all": "All open",
        "v_done": "Done in the last {n} days",
        "r_daily": "daily", "r_weekdays": "weekdays", "r_weekly": "weekly", "r_monthly": "monthly", "r_every": "every {n} days",
    },
    "uk": {
        "task_missing": "Задачі #{id} немає.", "h_m": "{h} год {m} хв", "h": "{h} год", "m": "{m} хв", "lt1": "менше 1 хв",
        "zero": "0 хв", "yesterday": "вчора", "today": "сьогодні", "tomorrow": "завтра", "overdue": "прострочено: ",
        "added": "Додано: ", "empty": "Порожньо.", "moved": "Перенесено: ", "completed": "Виконано: ",
        "reopened": "Відкрито знову: ",
        "nothing_to_edit": "Нічого змінювати: дай дату, час, #проєкт, !пріоритет або --rename.",
        "updated": "Оновлено: ", "deleted": "Видалено: ", "need_title": "Потрібна назва або --task ID.",
        "started": "Таймер пішов: {title}", "stopped_prev": "Зупинено «{title}» ({d}).", "no_timer": "Таймер не запущено.",
        "stopped": "Зупинено «{title}»: {d}.", "running": "Іде таймер: {title}{proj}, {d}.",
        "no_duration": "Не бачу тривалості. Приклад: log 45m рев'ю коду #робота", "untitled": "Без назви",
        "logged": "Записано {d}: {title}", "no_project": "без проєкту", "report": "Звіт за {n} дн.: {d}",
        "projects": "Проєкти:", "days": "Дні:", "tasks": "Задачі:", "no_projects": "Проєктів ще немає.",
        "v_today": "Сьогодні (з простроченими)", "v_upcoming": "Наступні {n} дн.", "v_inbox": "Вхідні",
        "v_all": "Усі відкриті", "v_done": "Виконані за {n} дн.",
        "r_daily": "щодня", "r_weekdays": "по буднях", "r_weekly": "щотижня", "r_monthly": "щомісяця", "r_every": "кожні {n} дн.",
    },
}
MONTHS = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "uk": ["січ", "лют", "бер", "квіт", "трав", "черв", "лип", "серп", "вер", "жовт", "лист", "груд"],
}
WD = {"en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], "uk": ["пн", "вт", "ср", "чт", "пт", "сб", "нд"]}
LANG = os.environ.get("NOSI_TEMPO_LANG") if os.environ.get("NOSI_TEMPO_LANG") in MSG else "en"


def L(key: str, **kw) -> str:
    return MSG[LANG][key].format(**kw) if kw else MSG[LANG][key]


def recur_label(recur: str | None) -> str:
    if not recur:
        return ""
    if recur.startswith("every:"):
        return L("r_every", n=recur.split(":", 1)[1])
    return L("r_" + recur)


class Fail(Exception):
    pass


def now() -> int:
    return int(time.time())


def today() -> date:
    return date.today()


def connect() -> sqlite3.Connection:
    path = Path(os.environ.get("NOSI_TEMPO_DB") or Path.home() / ".nosi-tempo" / "tempo.db")
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def project_id(db: sqlite3.Connection, name: str | None) -> int | None:
    if not name:
        return None
    row = db.execute("SELECT id FROM projects WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    return db.execute(
        "INSERT INTO projects(name, created_at) VALUES (?, ?)", (name, now())
    ).lastrowid


def get_task(db: sqlite3.Connection, task_id: int) -> dict:
    row = db.execute(TASK_SQL + " WHERE t.id = :id", {"id": task_id, "now": now()}).fetchone()
    if not row:
        raise Fail(L("task_missing", id=task_id))
    return dict(row)


def running(db: sqlite3.Connection) -> dict | None:
    row = db.execute(
        """SELECT e.*, p.name AS project FROM entries e
           LEFT JOIN projects p ON p.id = e.project_id WHERE e.stopped_at IS NULL"""
    ).fetchone()
    return dict(row) if row else None


# ---------- formatting ----------

def dur(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, m = seconds // 3600, seconds % 3600 // 60
    if h and m:
        return L("h_m", h=h, m=m)
    if h:
        return L("h", h=h)
    return L("m", m=m) if m else (L("lt1") if seconds else L("zero"))


def day_label(iso: str) -> str:
    d = date.fromisoformat(iso)
    delta = (d - today()).days
    if delta in (-1, 0, 1):
        return L({-1: "yesterday", 0: "today", 1: "tomorrow"}[delta])
    label = f"{WD[LANG][d.weekday()]}, {d.day} {MONTHS[LANG][d.month - 1]}"
    return label + (f" {d.year}" if d.year != today().year else "")


def task_line(t: dict) -> str:
    mark = {1: "!!! ", 2: "!! ", 3: "! "}.get(t["priority"], "")
    bits = []
    if t["due_date"]:
        due = day_label(t["due_date"]) + (f" {t['due_time']}" if t["due_time"] else "")
        if t["due_date"] < today().isoformat() and not t["done_at"]:
            due = L("overdue") + due
        bits.append(due)
    if t["project"]:
        bits.append("#" + t["project"])
    if t["recur"]:
        bits.append(recur_label(t["recur"]))
    if t["tracked"]:
        bits.append(dur(t["tracked"]))
    done = "✓ " if t["done_at"] else ""
    return f"[{t['id']}] {done}{mark}{t['title']}" + (f"  ({', '.join(bits)})" if bits else "")


# ---------- commands ----------

def cmd_add(db, a):
    p = parse_task(" ".join(a.text), today())
    tid = db.execute(
        """INSERT INTO tasks(project_id, title, priority, due_date, due_time, recur, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (project_id(db, p.project), p.title, p.priority,
         p.due_date.isoformat() if p.due_date else None, p.due_time, p.recur, now()),
    ).lastrowid
    t = get_task(db, tid)
    return t, L("added") + task_line(t)


def cmd_list(db, a):
    view = a.view
    params = {"now": now(), "today": today().isoformat()}
    where = "t.done_at IS NULL"
    order = "t.due_date IS NULL, t.due_date, t.due_time IS NULL, t.due_time, t.priority, t.id"
    if view == "today":
        where += " AND t.due_date <= :today"
    elif view == "upcoming":
        params["until"] = (today() + timedelta(days=a.days)).isoformat()
        where += " AND t.due_date > :today AND t.due_date <= :until"
    elif view == "inbox":
        where += " AND t.project_id IS NULL"
    elif view == "done":
        params["since"] = now() - a.days * 86400
        where, order = "t.done_at >= :since", "t.done_at DESC"
    if a.project:
        params["project"] = a.project.lstrip("#")
        where += " AND p.name = :project COLLATE NOCASE"
    rows = [dict(r) for r in db.execute(f"{TASK_SQL} WHERE {where} ORDER BY {order} LIMIT 300", params)]
    head = L("v_" + view, n=a.days) if view in ("upcoming", "done") else L("v_" + view)
    head += f" · #{params['project']}" if a.project else ""
    body = "\n".join(task_line(t) for t in rows) or L("empty")
    return rows, f"{head}\n{body}"


def cmd_done(db, a):
    out = []
    for tid in a.ids:
        t = get_task(db, tid)
        if t["done_at"]:
            out.append(t)
            continue
        if t["recur"]:
            base = date.fromisoformat(t["due_date"]) if t["due_date"] else today()
            nxt = next_due(base, t["recur"], today())
            db.execute("UPDATE tasks SET due_date = ? WHERE id = ?", (nxt.isoformat(), tid))
        else:
            db.execute("UPDATE tasks SET done_at = ? WHERE id = ?", (now(), tid))
        r = running(db)
        if r and r["task_id"] == tid and not t["recur"]:
            db.execute("UPDATE entries SET stopped_at = ? WHERE id = ?", (now(), r["id"]))
        out.append(get_task(db, tid))
    lines = [L("moved" if t["recur"] else "completed") + task_line(t) for t in out]
    return out, "\n".join(lines)


def cmd_reopen(db, a):
    db.execute("UPDATE tasks SET done_at = NULL WHERE id = ?", (a.id,))
    t = get_task(db, a.id)
    return t, L("reopened") + task_line(t)


def cmd_edit(db, a):
    t = get_task(db, a.id)
    fields: dict = {}
    if a.text:
        # the same parser: "tomorrow at 9 #work p2" updates only what it mentions
        raw = " ".join(a.text)
        p = parse_task(raw, today())
        if p.due_date:
            fields["due_date"] = p.due_date.isoformat()
        if p.due_time:
            fields["due_time"] = p.due_time
        if p.recur:
            fields["recur"] = p.recur
        if p.project:
            fields["project_id"] = project_id(db, p.project)
        if RX_PRIORITY.search(raw):
            fields["priority"] = p.priority
        if a.rename:
            fields["title"] = p.title
    if a.no_date:
        fields.update(due_date=None, due_time=None, recur=None)
    if a.inbox:
        fields["project_id"] = None
    if not fields:
        raise Fail(L("nothing_to_edit"))
    cols = ", ".join(f"{k} = ?" for k in fields)
    db.execute(f"UPDATE tasks SET {cols} WHERE id = ?", (*fields.values(), t["id"]))
    t = get_task(db, a.id)
    return t, L("updated") + task_line(t)


def cmd_delete(db, a):
    t = get_task(db, a.id)
    db.execute("DELETE FROM tasks WHERE id = ?", (a.id,))
    return t, L("deleted") + f"[{t['id']}] {t['title']}"


def _stop(db, stamp: int | None = None) -> dict | None:
    r = running(db)
    if r:
        db.execute("UPDATE entries SET stopped_at = ? WHERE id = ?", (stamp or now(), r["id"]))
        r["stopped_at"] = stamp or now()
    return r


def cmd_start(db, a):
    prev = _stop(db)
    if a.task:
        t = get_task(db, a.task)
        title, tid = t["title"], t["id"]
        pid = db.execute("SELECT project_id FROM tasks WHERE id = ?", (tid,)).fetchone()[0]
    else:
        p = parse_task(" ".join(a.text), today()) if a.text else None
        if not p or not p.title:
            raise Fail(L("need_title"))
        title, tid, pid = p.title, None, project_id(db, p.project)
    db.execute(
        "INSERT INTO entries(task_id, project_id, title, started_at) VALUES (?, ?, ?, ?)",
        (tid, pid, title, now()),
    )
    r = running(db)
    msg = L("started", title=title) + (f" #{r['project']}" if r["project"] else "")
    if prev:
        msg = L("stopped_prev", title=prev["title"], d=dur(prev["stopped_at"] - prev["started_at"])) + "\n" + msg
    return r, msg


def cmd_stop(db, a):
    r = _stop(db)
    if not r:
        return None, L("no_timer")
    return r, L("stopped", title=r["title"], d=dur(r["stopped_at"] - r["started_at"]))


def cmd_status(db, a):
    r = running(db)
    if not r:
        return None, L("no_timer")
    r["elapsed"] = now() - r["started_at"]
    proj = f" #{r['project']}" if r["project"] else ""
    return r, L("running", title=r["title"], proj=proj, d=dur(r["elapsed"]))


def cmd_log(db, a):
    secs, rest = parse_duration(" ".join(a.text))
    if secs <= 0:
        raise Fail(L("no_duration"))
    p = parse_task(rest, today()) if rest else None
    title = (p.title if p else "") or L("untitled")
    pid = project_id(db, p.project if p else None)
    tid = None
    if a.task:
        t = get_task(db, a.task)
        tid, title = t["id"], t["title"]
        pid = db.execute("SELECT project_id FROM tasks WHERE id = ?", (tid,)).fetchone()[0]
    end = now()
    if p and p.due_date and p.due_date < today():
        end = int(datetime.combine(p.due_date, datetime.max.time()).timestamp()) - 1
    db.execute(
        "INSERT INTO entries(task_id, project_id, title, started_at, stopped_at) VALUES (?, ?, ?, ?, ?)",
        (tid, pid, title, end - secs, end),
    )
    return {"title": title, "seconds": secs}, L("logged", d=dur(secs), title=title)


def day_start(d: date) -> int:
    return int(datetime.combine(d, datetime.min.time()).timestamp())


def cmd_report(db, a):
    first = today() - timedelta(days=a.days - 1)
    since, until = day_start(first), now()
    rows = db.execute(
        """SELECT e.title, e.started_at, COALESCE(e.stopped_at, :now) AS stopped_at,
                  COALESCE(p.name, :noproj) AS project
           FROM entries e LEFT JOIN projects p ON p.id = e.project_id
           WHERE COALESCE(e.stopped_at, :now) > :since AND e.started_at < :until""",
        {"now": until, "since": since, "until": until, "noproj": L("no_project")},
    ).fetchall()
    by_proj: dict[str, int] = {}
    by_task: dict[str, int] = {}
    by_day: dict[str, int] = {(first + timedelta(days=i)).isoformat(): 0 for i in range(a.days)}
    total = 0
    for r in rows:
        s, e = max(r["started_at"], since), min(r["stopped_at"], until)
        if e <= s:
            continue
        total += e - s
        by_proj[r["project"]] = by_proj.get(r["project"], 0) + e - s
        by_task[r["title"]] = by_task.get(r["title"], 0) + e - s
        # an entry crossing midnight is split between the two days
        d = datetime.fromtimestamp(s).date()
        while s < e:
            nxt = min(e, day_start(d + timedelta(days=1)))
            by_day[d.isoformat()] = by_day.get(d.isoformat(), 0) + nxt - s
            s, d = nxt, d + timedelta(days=1)

    def ranked(m):
        return sorted(m.items(), key=lambda kv: -kv[1])

    data = {"days": a.days, "total": total, "by_project": dict(ranked(by_proj)),
            "by_day": by_day, "by_task": dict(ranked(by_task)[:15])}
    top = max(by_day.values() or [0])
    lines = [L("report", n=a.days, d=dur(total)), "", L("projects")]
    lines += [f"  #{k}: {dur(v)}" for k, v in ranked(by_proj)] or ["  —"]
    lines += ["", L("days")]
    for k, v in by_day.items():
        bar = "█" * round(14 * v / top) if top else ""
        lines.append(f"  {day_label(k):<14} {bar} {dur(v) if v else ''}".rstrip())
    lines += ["", L("tasks")]
    lines += [f"  {k}: {dur(v)}" for k, v in ranked(by_task)[:15]] or ["  —"]
    return data, "\n".join(lines)


def cmd_projects(db, a):
    rows = [dict(r) for r in db.execute(
        """SELECT p.name, COUNT(t.id) AS open_tasks FROM projects p
           LEFT JOIN tasks t ON t.project_id = p.id AND t.done_at IS NULL
           GROUP BY p.id ORDER BY p.name""")]
    body = "\n".join(f"#{r['name']}: {r['open_tasks']}" for r in rows) or L("no_projects")
    return rows, body


def cmd_parse(db, a):
    p = parse_task(" ".join(a.text), today())
    data = {"title": p.title, "project": p.project, "priority": p.priority,
            "due_date": p.due_date.isoformat() if p.due_date else None,
            "due_time": p.due_time, "recur": p.recur}
    return data, json.dumps(data, ensure_ascii=False)


def build() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tempo", description="Nosi Tempo: tasks and time tracking")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--lang", choices=sorted(MSG), help="output language (default: $NOSI_TEMPO_LANG or en)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("add", help="add a task from natural language")
    s.add_argument("text", nargs="+")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("list", help="list tasks")
    s.add_argument("view", nargs="?", default="today",
                   choices=["today", "upcoming", "inbox", "all", "done"])
    s.add_argument("--project", "-p")
    s.add_argument("--days", type=int, default=14)
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("done", help="complete tasks (recurring ones move to the next date)")
    s.add_argument("ids", nargs="+", type=int)
    s.set_defaults(fn=cmd_done)

    s = sub.add_parser("reopen")
    s.add_argument("id", type=int)
    s.set_defaults(fn=cmd_reopen)

    s = sub.add_parser("edit", help="change date/time/project/priority/recurrence with quick-add syntax")
    s.add_argument("id", type=int)
    s.add_argument("text", nargs="*")
    s.add_argument("--rename", action="store_true", help="also use the remaining words as the new title")
    s.add_argument("--no-date", action="store_true", help="clear date, time and recurrence")
    s.add_argument("--inbox", action="store_true", help="move to Inbox (no project)")
    s.set_defaults(fn=cmd_edit)

    s = sub.add_parser("delete")
    s.add_argument("id", type=int)
    s.set_defaults(fn=cmd_delete)

    s = sub.add_parser("start", help="start a timer (stops the running one)")
    s.add_argument("text", nargs="*")
    s.add_argument("--task", type=int)
    s.set_defaults(fn=cmd_start)

    sub.add_parser("stop").set_defaults(fn=cmd_stop)
    sub.add_parser("status").set_defaults(fn=cmd_status)

    s = sub.add_parser("log", help="add time manually: 45m, 1h30m, 1:30, 2 год")
    s.add_argument("text", nargs="+")
    s.add_argument("--task", type=int)
    s.set_defaults(fn=cmd_log)

    s = sub.add_parser("report", help="time report")
    s.add_argument("--days", type=int, default=7)
    s.set_defaults(fn=cmd_report)

    sub.add_parser("projects").set_defaults(fn=cmd_projects)

    s = sub.add_parser("parse", help="dry run: show how text would be parsed")
    s.add_argument("text", nargs="+")
    s.set_defaults(fn=cmd_parse)
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    global LANG
    a = build().parse_args(argv)
    LANG = a.lang or LANG
    db = connect()
    try:
        data, text = a.fn(db, a)
        db.commit()
    except Fail as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False) if a.json else str(e), file=sys.stderr)
        return 1
    finally:
        db.close()
    print(json.dumps(data, ensure_ascii=False, default=str, indent=1) if a.json else text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
