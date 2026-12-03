from __future__ import annotations

from datetime import date
from html import escape

from .i18n import months, recur_label, t, weekdays


def duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    if hours and minutes:
        return t("dur_hm", h=hours, m=minutes)
    if hours:
        return t("dur_h", h=hours)
    if minutes:
        return t("dur_m", m=minutes)
    # без «<»: текст іде в Telegram як HTML, і «<1» ламав повідомлення
    return t("dur_lt1") if seconds else t("dur_0")


def clock(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}"


def day(d: date | str | None, today: date) -> str:
    if not d:
        return ""
    if isinstance(d, str):
        d = date.fromisoformat(d)
    delta = (d - today).days
    if delta == 0:
        return t("day_today")
    if delta == 1:
        return t("day_tomorrow")
    if delta == -1:
        return t("day_yesterday")
    label = f"{weekdays()[d.weekday()]}, {d.day} {months()[d.month - 1]}"
    if d.year != today.year:
        label += f" {d.year}"
    return label


def task_meta(task: dict, today: date) -> str:
    bits = []
    if task.get("due_date"):
        due = day(task["due_date"], today)
        if task.get("due_time"):
            due += f" {task['due_time']}"
        if task["due_date"] < today.isoformat():
            due = t("overdue", due=due)
        bits.append(due)
    if task.get("project"):
        bits.append(f"#{task['project']}")
    if task.get("recur"):
        bits.append(recur_label(task["recur"]))
    elif task.get("todoist_repeat"):
        bits.append(task["todoist_repeat"])
    if task.get("tracked"):
        bits.append(duration(task["tracked"]))
    return ", ".join(bits)


PRIORITY_MARK = {1: "!!! ", 2: "!! ", 3: "! ", 4: ""}


def task_line(task: dict, today: date, n: int | None = None) -> str:
    head = f"{n}. " if n is not None else ""
    title = escape(task["title"])
    mark = PRIORITY_MARK.get(task.get("priority", 4), "")
    meta = task_meta(task, today)
    line = f"{head}{mark}<b>{title}</b>"
    if meta:
        line += f"\n    <i>{escape(meta)}</i>"
    return line


def bar(value: int, top: int, width: int = 14) -> str:
    if top <= 0:
        return ""
    filled = round(width * value / top)
    return "█" * filled + "░" * (width - filled)
