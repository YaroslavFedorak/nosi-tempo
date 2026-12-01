"""Двостороння синхронізація з Todoist (API v1) за особистим токеном користувача.

Todoist — головне джерело для задач, що в ньому живуть: бот підтягує їх у свою базу,
а дії в боті (готово, дата, пріоритет, назва, видалення, нова задача) спершу йдуть у Todoist.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp

from .db import Store
from .parse import Parsed

log = logging.getLogger(__name__)

API = "https://api.todoist.com/api/v1"
TIMEOUT = aiohttp.ClientTimeout(total=20)
TOKEN_URL = "app.todoist.com/app/settings/integrations/developer"
SYNC_EVERY = 300  # фонова синхронізація, щоб нагадування з Todoist приходили вчасно
FRESH = 30  # списки не тягнуть Todoist частіше, ніж раз на стільки секунд

_last: dict[int, float] = {}
_locks: dict[int, asyncio.Lock] = {}

WEEKDAYS_EN = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class TodoistError(Exception):
    pass


async def _req(token: str, method: str, path: str, *, params: dict | None = None, json: dict | None = None) -> Any:
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.request(
                method, API + path, params=params, json=json, headers={"Authorization": f"Bearer {token}"}
            ) as resp:
                if resp.status == 404:
                    return None
                if resp.status in (401, 403):
                    raise TodoistError("Todoist не прийняв токен. Підключи його заново: /todoist")
                if resp.status >= 400:
                    body = (await resp.text())[:200]
                    log.warning("Todoist %s %s -> %s %s", method, path, resp.status, body)
                    raise TodoistError(f"Todoist відповів помилкою {resp.status}. Спробуй трохи згодом.")
                if resp.status == 204:
                    return {}
                return await resp.json()
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise TodoistError("Todoist зараз недоступний. Спробуй трохи згодом.") from exc


async def _paged(token: str, path: str) -> list[dict]:
    out: list[dict] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = await _req(token, "GET", path, params=params) or {}
        out += data.get("results", [])
        cursor = data.get("next_cursor")
        if not cursor:
            return out


async def check_token(token: str) -> bool | None:
    """True — токен робочий, False — Todoist його відхилив, None — перевірити не вдалося."""
    try:
        await _req(token, "GET", "/projects", params={"limit": 1})
        return True
    except TodoistError as exc:
        return False if "токен" in str(exc) else None


def parse_due(due: dict | None, tz: ZoneInfo) -> tuple[str | None, str | None]:
    if not due or not due.get("date"):
        return None, None
    raw = due["date"]
    if "T" not in raw:
        return raw[:10], None
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo:  # час із фіксованим поясом приходить в UTC
        dt = dt.astimezone(tz)
    return dt.date().isoformat(), dt.strftime("%H:%M")


def to_local(task: dict, tz: ZoneInfo) -> dict:
    due = task.get("due")
    due_date, due_time = parse_due(due, tz)
    # у Todoist 4 — найтерміновіше, у боті навпаки !1
    priority = min(4, max(1, 5 - int(task.get("priority") or 1)))
    return {
        "todoist_id": str(task["id"]),
        "title": task.get("content") or "Без назви",
        "notes": task.get("description") or "",
        "priority": priority,
        "due_date": due_date,
        "due_time": due_time,
        "project_tid": str(task.get("project_id") or ""),
        "repeat": due.get("string") if due and due.get("is_recurring") else None,
    }


def due_body(due_date: str | None, due_time: str | None, tz: ZoneInfo) -> dict:
    if not due_date:
        return {"due_string": "no date", "due_lang": "en"}
    if due_time:
        dt = datetime.fromisoformat(f"{due_date}T{due_time}").replace(tzinfo=tz)
        return {"due_datetime": dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return {"due_date": due_date}


def recur_string(recur: str, due: date | None, due_time: str | None) -> str:
    if recur == "daily":
        text = "every day"
    elif recur == "weekdays":
        text = "every weekday"
    elif recur == "weekly" and due:
        text = f"every {WEEKDAYS_EN[due.weekday()]}"
    elif recur == "monthly" and due:
        n = due.day
        suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        text = f"every {n}{suffix}"
    elif recur.startswith("every:"):
        text = f"every {recur.split(':', 1)[1]} days"
    else:
        text = {"weekly": "every week", "monthly": "every month"}.get(recur, "every day")
    return f"{text} at {due_time}" if due_time else text


async def sync(store: Store, uid: int, max_age: float = FRESH) -> bool:
    """Підтягує задачі з Todoist. False — Todoist не підключено. Помилка мережі — TodoistError."""
    token = await store.todoist_token(uid)
    if not token:
        return False
    lock = _locks.setdefault(uid, asyncio.Lock())
    async with lock:
        if time.monotonic() - _last.get(uid, float("-inf")) < max_age:
            return True
        projects, tasks = await asyncio.gather(_paged(token, "/projects"), _paged(token, "/tasks"))
        await store.apply_todoist(
            uid,
            [
                {"todoist_id": str(p["id"]), "name": p.get("name") or "Проєкт", "inbox": bool(p.get("inbox_project"))}
                for p in projects
                if not p.get("is_deleted") and not p.get("is_archived")
            ],
            [to_local(t, store.tz) for t in tasks if not t.get("checked") and not t.get("is_deleted")],
        )
        _last[uid] = time.monotonic()
    return True


def forget(uid: int) -> None:
    _last.pop(uid, None)


async def loop(store: Store) -> None:
    while True:
        await asyncio.sleep(SYNC_EVERY)
        for uid in await store.todoist_users():
            try:
                await sync(store, uid, max_age=SYNC_EVERY / 2)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("фонова синхронізація Todoist для %s не вдалася: %s", uid, exc)


async def _project_tid(store: Store, token: str, task: dict) -> str | None:
    if not task["project_id"]:
        return None
    tid = await store.project_todoist_id(task["project_id"])
    if not tid:
        created = await _req(token, "POST", "/projects", json={"name": task["project"]})
        tid = str(created["id"])
        await store.set_project_todoist_id(task["project_id"], tid)
    return tid


async def add(store: Store, uid: int, parsed: Parsed) -> dict:
    """Додає задачу в боті й, якщо Todoist підключено, одразу створює її там."""
    task = await store.add_task(uid, parsed)
    token = await store.todoist_token(uid)
    if not token:
        return task
    try:
        body: dict[str, Any] = {"content": task["title"], "priority": 5 - task["priority"]}
        if parsed.recur:
            body.update(due_string=recur_string(parsed.recur, parsed.due_date, parsed.due_time), due_lang="en")
        elif task["due_date"]:
            body.update(due_body(task["due_date"], task["due_time"], store.tz))
        if pid := await _project_tid(store, token, task):
            body["project_id"] = pid
        created = await _req(token, "POST", "/tasks", json=body)
        await store.link_task(task["id"], to_local(created, store.tz))
    except TodoistError as exc:
        # задача лишається в боті, щоб нічого не загубити
        log.warning("не вдалося створити задачу в Todoist: %s", exc)
    return await store.task(uid, task["id"])


async def complete(store: Store, uid: int, task: dict) -> dict:
    if not task["todoist_id"] or not (token := await store.todoist_token(uid)):
        return await store.complete_task(uid, task["id"])
    await _req(token, "POST", f"/tasks/{task['todoist_id']}/close")
    if task["todoist_repeat"]:
        # повтор Todoist переносить сам — забираємо нову дату
        await sync(store, uid, max_age=0)
        return await store.task(uid, task["id"])
    return await store.complete_task(uid, task["id"])


async def reopen(store: Store, uid: int, task: dict) -> dict:
    if task["todoist_id"] and (token := await store.todoist_token(uid)):
        await _req(token, "POST", f"/tasks/{task['todoist_id']}/reopen")
    return await store.reopen_task(uid, task["id"])


async def update(store: Store, uid: int, task: dict, **fields: Any) -> dict:
    if task["todoist_id"] and (token := await store.todoist_token(uid)):
        body: dict[str, Any] = {}
        if "title" in fields:
            body["content"] = fields["title"]
        if "priority" in fields:
            body["priority"] = 5 - int(fields["priority"])
        if "due_date" in fields or "due_time" in fields:
            due_date = fields.get("due_date", task["due_date"])
            due_time = fields.get("due_time", task["due_time"]) if due_date else None
            body.update(due_body(due_date, due_time, store.tz))
        if body:
            await _req(token, "POST", f"/tasks/{task['todoist_id']}", json=body)
            if "due_date" in fields or "due_time" in fields:
                fields["todoist_repeat"] = None  # нова конкретна дата замінює повтор у Todoist
    return await store.update_task(uid, task["id"], **fields)


async def delete(store: Store, uid: int, task: dict) -> None:
    if task["todoist_id"] and (token := await store.todoist_token(uid)):
        await _req(token, "DELETE", f"/tasks/{task['todoist_id']}")
    await store.delete_task(uid, task["id"])
