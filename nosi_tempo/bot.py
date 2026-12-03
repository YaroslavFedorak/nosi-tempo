from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta
from html import escape
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    TelegramObject,
)

from . import ai, fmt, i18n, todoist
from .config import Settings
from .db import Store, now
from .i18n import recur_label, t
from .parse import RX_PROJECT, parse_duration, parse_task

log = logging.getLogger(__name__)
router = Router()

MENU = ("btn_today", "btn_inbox", "btn_next", "btn_timer", "btn_report", "btn_projects")
MENU_BUTTONS = set().union(*(i18n.both(k) for k in MENU))
VIEWS = {"today": "view_today", "inbox": "view_inbox", "upcoming": "view_upcoming", "project": ""}
LANG_NAMES = {"uk": "Українська", "en": "English"}


class Users(BaseMiddleware):

    def __init__(self, store: Store):
        self.store = store

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None:
            return None
        lang = await self.store.ensure_user(user.id, user.full_name or "", i18n.from_telegram(user.language_code))
        i18n.use(lang)
        return await handler(event, data)


class ListCb(CallbackData, prefix="l"):
    view: str
    pid: int = 0


class TaskCb(CallbackData, prefix="t"):
    action: str
    id: int
    arg: str = ""
    view: str = "today"


class TimerCb(CallbackData, prefix="tm"):
    action: str
    n: int = 0


class AiCb(CallbackData, prefix="ai"):
    action: str
    provider: str = ""


class TodoistCb(CallbackData, prefix="td"):
    action: str


class LangCb(CallbackData, prefix="lg"):
    lang: str


class Rename(StatesGroup):
    title = State()


class AddKey(StatesGroup):
    key = State()


class AddTodoist(StatesGroup):
    token = State()


async def has_ai(store: Store, uid: int) -> bool:
    return bool(await store.ai_key_providers(uid))


def main_kb(ai_on: bool) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=t(k)) for k in MENU[:3]],
        [KeyboardButton(text=t(k)) for k in MENU[3:]],
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder=t("placeholder_ai") if ai_on else t("placeholder"),
    )


def ikb(rows: list[list[tuple[str, CallbackData]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, callback_data=cb.pack()) for text, cb in row] for row in rows if row
        ]
    )


def short(text: str, n: int = 30) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


async def render_list(store: Store, uid: int, view: str, pid: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    warning = ""
    try:
        await todoist.sync(store, uid)
    except todoist.TodoistError as exc:
        warning = f"\n\n<i>{t('todoist_stale', err=escape(str(exc)))}</i>"
    tasks = await store.tasks(uid, view, pid or None)
    today = store.today()
    title = t(VIEWS[view]) if VIEWS.get(view) else ""
    if view == "project":
        projects = {p["id"]: p["name"] for p in await store.projects(uid)}
        title = f"#{projects.get(pid, t('project_fallback'))}"

    if not tasks:
        empty = t("empty_" + view) if view in ("today", "inbox", "upcoming") else t("empty_project")
        text = f"<b>{escape(title)}</b>\n\n{empty}"
    else:
        lines = [fmt.task_line(task, today, i + 1) for i, task in enumerate(tasks[:30])]
        more = "\n\n" + t("and_more", n=len(tasks) - 30) if len(tasks) > 30 else ""
        text = f"<b>{escape(title)}</b>  {len(tasks)}\n\n" + "\n".join(lines) + more
    text += warning

    rows: list[list[tuple[str, CallbackData]]] = []
    for i, task in enumerate(tasks[:15]):
        rows.append(
            [
                (f"{i + 1}. {short(task['title'], 26)}", TaskCb(action="open", id=task["id"], view=view)),
                (t("btn_done"), TaskCb(action="ldone", id=task["id"], view=view, arg=str(pid))),
            ]
        )
    switch = [(t(k), ListCb(view=v)) for v, k in (("today", "btn_today"), ("inbox", "btn_inbox"), ("upcoming", "btn_next")) if v != view]
    rows.append(switch)
    return text, ikb(rows)


def task_card(task: dict, today: date, view: str) -> tuple[str, InlineKeyboardMarkup]:
    lines = [f"<b>{escape(task['title'])}</b>"]
    if task["due_date"]:
        due = fmt.day(task["due_date"], today) + (t("card_at", time=task["due_time"]) if task["due_time"] else "")
        lines.append(t("card_when", due=due))
    if task["recur"]:
        lines.append(t("card_repeat", r=recur_label(task["recur"])))
    elif task.get("todoist_repeat"):
        lines.append(t("card_repeat", r=escape(task["todoist_repeat"])))
    lines.append(t("card_project", p="#" + escape(task["project"]) if task["project"] else t("card_inbox")))
    lines.append(t("card_priority", p=task["priority"]))
    if task["tracked"]:
        lines.append(t("card_tracked", d=fmt.duration(task["tracked"])))
    if task["notes"]:
        lines.append(f"\n{escape(task['notes'])}")
    if task.get("todoist_id"):
        lines.append(f"<i>{t('card_synced')}</i>")
    if task["done_at"]:
        lines.append("\n" + t("card_done"))

    tid = task["id"]

    def cb(action: str, arg: str = "") -> TaskCb:
        return TaskCb(action=action, id=tid, arg=arg, view=view)

    first = [(t("btn_undo"), cb("undo"))] if task["done_at"] else [(t("btn_done"), cb("done")), (t("btn_go"), cb("go"))]
    rows = [
        first,
        [
            (t("btn_today_short"), cb("due", "0")),
            (t("btn_tomorrow"), cb("due", "1")),
            (t("btn_plus7"), cb("due", "7")),
            (t("btn_nodate"), cb("due", "x")),
        ],
        [(t("btn_priority", p=p), cb("pri", str(p))) for p in (1, 2, 3, 4) if p != task["priority"]],
        [(t("btn_rename"), cb("ren")), (t("btn_delete"), cb("del"))],
        [(t("btn_back"), ListCb(view=view if view in VIEWS else "today"))],
    ]
    return "\n".join(lines), ikb(rows)


async def render_timer(store: Store, uid: int) -> tuple[str, InlineKeyboardMarkup]:
    running = await store.running(uid)
    report = await store.report(uid, 1)
    today_total = t("today_total", d=fmt.duration(report["total"]))
    if running:
        elapsed = now() - running["started_at"]
        started = store.local(running["started_at"]).strftime("%H:%M")
        project = f"\n#{escape(running['project'])}" if running["project"] else ""
        text = (
            f"<b>{escape(running['title'])}</b>{project}\n\n"
            f"<code>{fmt.clock(elapsed)}</code>  {t('since', time=started)}\n\n{today_total}"
        )
        return text, ikb([[(t("btn_stop"), TimerCb(action="stop")), (t("btn_refresh"), TimerCb(action="show"))]])

    recent = await store.recent_titles(uid, 5)
    text = t("timer_idle", total=today_total)
    if recent:
        text += t("timer_recent")
    rows = [[(short(r["title"], 40), TimerCb(action="again", n=i))] for i, r in enumerate(recent)]
    return text, ikb(rows)


async def render_report(store: Store, uid: int, days: int = 7) -> str:
    r = await store.report(uid, days)
    if not r["total"]:
        return t("report_empty")
    top = r["by_project"][0]["seconds"]
    lines = [f"<b>{t('report_week')}</b>  {fmt.duration(r['total'])}", "", f"<b>{t('report_projects')}</b>", "<pre>"]
    for row in r["by_project"]:
        lines.append(f"{short(row['name'], 16):<16} {fmt.bar(row['seconds'], top, 10)} {fmt.duration(row['seconds'])}")
    lines += ["</pre>", f"<b>{t('report_days')}</b>", "<pre>"]
    peak = max(d["seconds"] for d in r["by_day"]) or 1
    for d in r["by_day"]:
        day = date.fromisoformat(d["date"])
        label = f"{i18n.weekdays()[day.weekday()]} {day.day:>2}"
        lines.append(f"{label}  {fmt.bar(d['seconds'], peak, 12)} {fmt.duration(d['seconds']) if d['seconds'] else ''}")
    lines.append("</pre>")
    if r["by_task"]:
        lines.append(f"<b>{t('report_top')}</b>")
        for row in r["by_task"][:5]:
            lines.append(f"{escape(short(row['name'], 40))} — {fmt.duration(row['seconds'])}")
    return "\n".join(lines)


async def edit_or_send(cq: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None) -> None:
    try:
        await cq.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            await cq.message.answer(text, reply_markup=kb)


async def send_help(message: Message, store: Store) -> None:
    ai_on = await has_ai(store, message.from_user.id)
    await message.answer(t("help") + t("help_ai_on" if ai_on else "help_ai_off"), reply_markup=main_kb(ai_on))


def provider_rows(providers: list[str]) -> list[list[tuple[str, CallbackData]]]:
    return [[(t("connect_provider", name=ai.LABELS[p]), AiCb(action="add", provider=p))] for p in providers]


@router.message(CommandStart())
async def on_start(message: Message, state: FSMContext, store: Store) -> None:
    await state.clear()
    await send_help(message, store)
    uid = message.from_user.id
    if not await store.ai_offered(uid) and not await has_ai(store, uid):
        await store.mark_ai_offered(uid)
        rows = provider_rows(list(ai.LABELS)) + [[(t("not_now"), AiCb(action="skip"))]]
        await message.answer(t("offer"), reply_markup=ikb(rows))


@router.message(Command("help"))
async def on_help(message: Message, store: Store) -> None:
    await send_help(message, store)


@router.message(Command("today"))
@router.message(F.text.in_(i18n.both("btn_today")))
async def on_today(message: Message, store: Store) -> None:
    text, kb = await render_list(store, message.from_user.id, "today")
    await message.answer(text, reply_markup=kb)


@router.message(Command("inbox"))
@router.message(F.text.in_(i18n.both("btn_inbox")))
async def on_inbox(message: Message, store: Store) -> None:
    text, kb = await render_list(store, message.from_user.id, "inbox")
    await message.answer(text, reply_markup=kb)


@router.message(Command("upcoming"))
@router.message(F.text.in_(i18n.both("btn_next")))
async def on_upcoming(message: Message, store: Store) -> None:
    text, kb = await render_list(store, message.from_user.id, "upcoming")
    await message.answer(text, reply_markup=kb)


@router.message(Command("projects"))
@router.message(F.text.in_(i18n.both("btn_projects")))
async def on_projects(message: Message, store: Store) -> None:
    projects = await store.projects(message.from_user.id)
    if not projects:
        await message.answer(t("no_projects"))
        return
    rows = [[(f"#{short(p['name'], 28)}  {p['open']}", ListCb(view="project", pid=p["id"]))] for p in projects]
    await message.answer(f"<b>{t('projects_title')}</b>", reply_markup=ikb(rows))


@router.callback_query(ListCb.filter())
async def on_list_cb(cq: CallbackQuery, callback_data: ListCb, store: Store) -> None:
    text, kb = await render_list(store, cq.from_user.id, callback_data.view, callback_data.pid)
    await edit_or_send(cq, text, kb)
    await cq.answer()


@router.callback_query(TaskCb.filter())
async def on_task_cb(cq: CallbackQuery, callback_data: TaskCb, store: Store, state: FSMContext) -> None:
    uid, tid, action, view = cq.from_user.id, callback_data.id, callback_data.action, callback_data.view
    task = await store.task(uid, tid)
    if not task:
        await cq.answer(t("task_gone"), show_alert=True)
        return

    try:
        await handle_task_action(cq, callback_data, store, state, task)
    except todoist.TodoistError as exc:
        # у Todoist зміну не записано — у боті теж нічого не міняємо
        await cq.answer(str(exc), show_alert=True)


async def handle_task_action(
    cq: CallbackQuery, callback_data: TaskCb, store: Store, state: FSMContext, task: dict
) -> None:
    uid, tid, action, view = cq.from_user.id, callback_data.id, callback_data.action, callback_data.view
    today = store.today()
    note = None
    if action in ("done", "ldone"):
        task = await todoist.complete(store, uid, task)
        repeats = task["recur"] or task["todoist_repeat"]
        note = t("next_time", day=fmt.day(task["due_date"], today)) if repeats and task["due_date"] else t("done")
        if action == "ldone":
            text, kb = await render_list(store, uid, view, int(callback_data.arg or 0))
            await edit_or_send(cq, text, kb)
            await cq.answer(note)
            return
    elif action == "undo":
        task = await todoist.reopen(store, uid, task)
    elif action == "go":
        await store.start(uid, task_id=tid)
        text, kb = await render_timer(store, uid)
        await edit_or_send(cq, text, kb)
        await cq.answer(t("timer_started"))
        return
    elif action == "due":
        arg = callback_data.arg
        due = None if arg == "x" else (today + timedelta(days=int(arg))).isoformat()
        fields: dict[str, Any] = {"due_date": due}
        if due is None:
            fields.update(due_time=None, recur=None)
        task = await todoist.update(store, uid, task, **fields)
    elif action == "pri":
        task = await todoist.update(store, uid, task, priority=int(callback_data.arg))
    elif action == "del":
        await todoist.delete(store, uid, task)
        text, kb = await render_list(store, uid, view if view in VIEWS else "today")
        await edit_or_send(cq, text, kb)
        await cq.answer(t("deleted"))
        return
    elif action == "ren":
        await state.set_state(Rename.title)
        await state.update_data(task_id=tid)
        await cq.message.answer(t("rename_prompt", title=escape(task["title"])))
        await cq.answer()
        return

    text, kb = task_card(task, today, view)
    await edit_or_send(cq, text, kb)
    await cq.answer(note)


@router.message(Rename.title, F.text, ~F.text.in_(MENU_BUTTONS), ~F.text.startswith("/"))
async def on_rename(message: Message, state: FSMContext, store: Store) -> None:
    data = await state.get_data()
    await state.clear()
    uid = message.from_user.id
    task = await store.task(uid, data["task_id"])
    if not task:
        return
    try:
        task = await todoist.update(store, uid, task, title=message.text.strip()[:300])
    except todoist.TodoistError as exc:
        await message.answer(escape(str(exc)))
        return
    if task:
        text, kb = task_card(task, store.today(), "today")
        await message.answer(text, reply_markup=kb)


@router.message(Command("timer"))
@router.message(F.text.in_(i18n.both("btn_timer")))
async def on_timer(message: Message, store: Store) -> None:
    text, kb = await render_timer(store, message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.message(Command("go"))
async def on_go(message: Message, command: CommandObject, store: Store) -> None:
    args = (command.args or "").strip()
    if not args:
        text, kb = await render_timer(store, message.from_user.id)
        await message.answer(text, reply_markup=kb)
        return
    project = None
    if m := RX_PROJECT.search(args):
        project = m.group(1).replace("_", " ")
        args = (args[: m.start()] + args[m.end() :]).strip()
    await store.start(message.from_user.id, title=args, project=project)
    text, kb = await render_timer(store, message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.message(Command("stop"))
async def on_stop(message: Message, store: Store) -> None:
    entry = await store.stop(message.from_user.id)
    if not entry:
        await message.answer(t("timer_not_running"))
        return
    spent = entry["stopped_at"] - entry["started_at"]
    await message.answer(t("stopped", title=escape(entry["title"]), d=fmt.duration(spent)))


@router.message(Command("log"))
async def on_log(message: Message, command: CommandObject, store: Store) -> None:
    args = (command.args or "").strip()
    project = None
    if m := RX_PROJECT.search(args):
        project = m.group(1).replace("_", " ")
        args = (args[: m.start()] + args[m.end() :]).strip()
    seconds, title = parse_duration(args)
    if not seconds:
        await message.answer(t("log_format"))
        return
    entry = await store.log(message.from_user.id, title, seconds, project)
    tail = t("logged_in", p=escape(entry["project"])) if entry["project"] else ""
    await message.answer(t("logged", d=fmt.duration(seconds), title=escape(entry["title"]), tail=tail))


@router.callback_query(TimerCb.filter())
async def on_timer_cb(cq: CallbackQuery, callback_data: TimerCb, store: Store) -> None:
    uid = cq.from_user.id
    note = None
    if callback_data.action == "stop":
        entry = await store.stop(uid)
        if entry:
            note = t("logged_short", d=fmt.duration(entry["stopped_at"] - entry["started_at"]))
    elif callback_data.action == "again":
        recent = await store.recent_titles(uid, 5)
        if callback_data.n < len(recent):
            r = recent[callback_data.n]
            await store.start(uid, title=r["title"], task_id=r["task_id"], project_id=r["project_id"])
    text, kb = await render_timer(store, uid)
    await edit_or_send(cq, text, kb)
    await cq.answer(note)


@router.message(Command("report"))
@router.message(F.text.in_(i18n.both("btn_report")))
async def on_report(message: Message, store: Store) -> None:
    await message.answer(await render_report(store, message.from_user.id))


async def render_ai(store: Store, uid: int) -> tuple[str, InlineKeyboardMarkup]:
    connected = await store.ai_key_providers(uid)
    missing = [p for p in ai.LABELS if p not in connected]
    if not connected:
        text = t("offer").rsplit("\n\n", 1)[0] + "\n\n" + t("ai_pick")
        return text, ikb(provider_rows(missing))

    current = await ai.pick_provider(store, uid)
    rows: list[list[tuple[str, CallbackData]]] = []
    for p in connected:
        mark = "● " if p == current else ""
        rows.append(
            [(mark + ai.LABELS[p], AiCb(action="use", provider=p)), (t("ai_delete_key"), AiCb(action="del", provider=p))]
        )
    rows += provider_rows(missing)
    text = t("ai_current", name=ai.LABELS[current])
    return text, ikb(rows)


@router.message(Command("ai"))
async def on_ai(message: Message, command: CommandObject, state: FSMContext, settings: Settings, store: Store) -> None:
    await state.clear()
    if command.args and await has_ai(store, message.from_user.id):
        await answer_ai(message, command.args, settings, store)
        return
    text, kb = await render_ai(store, message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.callback_query(AiCb.filter())
async def on_ai_cb(cq: CallbackQuery, callback_data: AiCb, state: FSMContext, store: Store) -> None:
    uid, action, provider = cq.from_user.id, callback_data.action, callback_data.provider
    if action == "skip":
        await state.clear()
        await edit_or_send(cq, t("ai_skip"), None)
        await cq.answer()
        return
    if action == "add":
        url, price = ai.KEY_HELP[provider]
        await state.set_state(AddKey.key)
        await state.update_data(provider=provider)
        await edit_or_send(
            cq,
            t("ai_add_steps", name=ai.LABELS[provider], price=t(price), url=url),
            ikb([[(t("cancel"), AiCb(action="cancel"))]]),
        )
        await cq.answer()
        return
    note = None
    if action == "cancel":
        await state.clear()
    elif action == "use":
        await store.set_ai_provider(uid, provider)
    elif action == "del":
        await store.delete_ai_key(uid, provider)
        note = t("ai_key_deleted", name=ai.LABELS[provider])
    text, kb = await render_ai(store, uid)
    await edit_or_send(cq, text, kb)
    await cq.answer(note)


@router.message(AddKey.key, F.text, ~F.text.in_(MENU_BUTTONS), ~F.text.startswith("/"))
async def on_key(message: Message, state: FSMContext, settings: Settings, store: Store) -> None:
    provider = (await state.get_data())["provider"]
    key = message.text.strip()
    if len(key) < 20 or any(c.isspace() for c in key):
        # схоже на звичайне повідомлення: виходимо з режиму ключа і обробляємо його як завжди
        await state.clear()
        await on_text(message, settings, store)
        return
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await message.bot.send_chat_action(message.chat.id, "typing")
    ok = await ai.check_key(settings, provider, key)
    if ok is False:
        await message.answer(t("ai_key_rejected", name=ai.LABELS[provider]))
        return
    await state.clear()
    await store.set_ai_key(message.from_user.id, provider, key)
    note = "" if ok else t("ai_key_unchecked")
    await message.answer(t("ai_connected", name=ai.LABELS[provider], note=note), reply_markup=main_kb(True))


@router.message(Command("forget"))
async def on_forget(message: Message, store: Store) -> None:
    await store.ai_forget(message.from_user.id)
    await message.answer(t("forgot"))


async def keep_typing(bot: Bot, chat_id: int) -> None:
    # статус «друкує» в Telegram гасне через 5 секунд, тому оновлюємо його, поки чекаємо модель
    while True:
        try:
            await bot.send_chat_action(chat_id, "typing")
        except TelegramBadRequest:
            pass
        await asyncio.sleep(4)


async def answer_ai(message: Message, question: str, settings: Settings, store: Store) -> None:
    placeholder = await message.answer(f"<i>{t('thinking')}</i>")
    typing = asyncio.create_task(keep_typing(message.bot, message.chat.id))
    try:
        result = await ai.ask(settings, store, message.from_user.id, question)
    except ai.AIError as exc:
        await placeholder.edit_text(escape(str(exc)))
        return
    except Exception:
        log.exception("помилка асистента")
        await placeholder.edit_text(t("ai_failed"))
        return
    finally:
        typing.cancel()

    text = escape(result["reply"])
    if result["added"]:
        text += f"\n\n<b>{t('ai_added')}</b>\n" + "\n".join(f"— {escape(task['title'])}" for task in result["added"])
    text += f"\n\n<i>{result['label']}</i>"
    chunks = [text[i : i + 4000] for i in range(0, len(text), 4000)]
    await placeholder.edit_text(chunks[0])
    for chunk in chunks[1:]:
        await message.answer(chunk)


async def render_todoist(store: Store, uid: int) -> tuple[str, InlineKeyboardMarkup]:
    if not await store.todoist_token(uid):
        return t("td_off"), ikb([[(t("td_connect"), TodoistCb(action="add"))]])
    try:
        await todoist.sync(store, uid)
        status = t("td_ok")
    except todoist.TodoistError as exc:
        status = escape(str(exc))
    open_count = len([task for task in await store.tasks(uid, "all") if task["todoist_id"]])
    text = t("td_on", n=open_count, status=status)
    return text, ikb(
        [[(t("td_refresh"), TodoistCb(action="sync"))], [(t("td_disconnect"), TodoistCb(action="del"))]]
    )


@router.message(Command("todoist"))
async def on_todoist(message: Message, state: FSMContext, store: Store) -> None:
    await state.clear()
    log.info("todoist: user %s opened /todoist", message.from_user.id)
    text, kb = await render_todoist(store, message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.callback_query(TodoistCb.filter())
async def on_todoist_cb(cq: CallbackQuery, callback_data: TodoistCb, state: FSMContext, store: Store) -> None:
    uid, action = cq.from_user.id, callback_data.action
    log.info("todoist: user %s pressed %s", uid, action)
    note = None
    if action == "add":
        await state.set_state(AddTodoist.token)
        await edit_or_send(
            cq,
            t("td_steps", url=todoist.TOKEN_URL),
            ikb([[(t("cancel"), TodoistCb(action="cancel"))]]),
        )
        await cq.answer()
        return
    if action == "cancel":
        await state.clear()
    elif action == "sync":
        todoist.forget(uid)
        note = t("td_refreshed")
    elif action == "del":
        await store.delete_todoist(uid)
        todoist.forget(uid)
        note = t("td_disconnected")
    text, kb = await render_todoist(store, uid)
    await edit_or_send(cq, text, kb)
    await cq.answer(note)


@router.message(AddTodoist.token, F.text, ~F.text.in_(MENU_BUTTONS), ~F.text.startswith("/"))
async def on_todoist_token(message: Message, state: FSMContext, settings: Settings, store: Store) -> None:
    token = message.text.strip()
    if len(token) < 30 or any(c.isspace() for c in token):
        log.info("todoist: user %s sent text that is not a token (len %s), treating as a task", message.from_user.id, len(token))
        # схоже на звичайне повідомлення: виходимо з режиму токена і обробляємо його як завжди
        await state.clear()
        await on_text(message, settings, store)
        return
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await message.bot.send_chat_action(message.chat.id, "typing")
    ok = await todoist.check_token(token)
    log.info("todoist: token check for user %s -> %s", message.from_user.id, ok)
    if ok is False:
        await message.answer(t("td_token_rejected"))
        return
    if ok is None:
        await message.answer(t("td_unreachable"))
        return
    await state.clear()
    uid = message.from_user.id
    await store.set_todoist_token(uid, token)
    todoist.forget(uid)
    try:
        await todoist.sync(store, uid)
    except todoist.TodoistError as exc:
        await message.answer(t("td_first_sync_failed", err=escape(str(exc))))
        return
    count = len([task for task in await store.tasks(uid, "all") if task["todoist_id"]])
    log.info("todoist: user %s connected, %s open tasks synced", uid, count)
    await message.answer(t("td_connected", n=count))
    text, kb = await render_list(store, uid, "today")
    await message.answer(text, reply_markup=kb)


@router.message(Command("lang"))
async def on_lang(message: Message) -> None:
    rows = [[(name, LangCb(lang=code)) for code, name in LANG_NAMES.items()]]
    await message.answer(t("lang_prompt"), reply_markup=ikb(rows))


@router.callback_query(LangCb.filter())
async def on_lang_cb(cq: CallbackQuery, callback_data: LangCb, store: Store) -> None:
    await store.set_lang(cq.from_user.id, callback_data.lang)
    i18n.use(callback_data.lang)
    await edit_or_send(cq, t("lang_set"), None)
    await cq.answer()
    ai_on = await has_ai(store, cq.from_user.id)
    await cq.message.answer(t("help") + t("help_ai_on" if ai_on else "help_ai_off"), reply_markup=main_kb(ai_on))


# має бути останнім хендлером: ловить будь-який текст як нову задачу


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message, settings: Settings, store: Store) -> None:
    text = message.text.strip()
    if text.startswith("?") and await has_ai(store, message.from_user.id):
        await answer_ai(message, text.lstrip("? ").strip() or text, settings, store)
        return
    task = await todoist.add(store, message.from_user.id, parse_task(text, store.today()))
    card, kb = task_card(task, store.today(), "today")
    await message.answer(t("added") + "\n\n" + card, reply_markup=kb)


async def reminders(bot: Bot, store: Store) -> None:
    while True:
        try:
            for task in await store.due_reminders():
                await store.mark_reminded(task["id"])
                i18n.use(await store.lang(task["user_id"]))
                kb = ikb(
                    [
                        [
                            (t("btn_done"), TaskCb(action="done", id=task["id"])),
                            (t("btn_go"), TaskCb(action="go", id=task["id"])),
                        ],
                        [(t("btn_tomorrow"), TaskCb(action="due", id=task["id"], arg="1"))],
                    ]
                )
                await bot.send_message(task["user_id"], t("reminder", title=escape(task["title"])), reply_markup=kb)
        except asyncio.CancelledError:
            raise
        except Exception:  # помилка відправки не повинна зупиняти цикл
            log.exception("помилка в циклі нагадувань")
        await asyncio.sleep(30)


async def setup(bot: Bot, dp: Dispatcher, store: Store) -> None:
    users = Users(store)
    dp.message.outer_middleware(users)
    dp.callback_query.outer_middleware(users)
    dp.include_router(router)

    # англійське меню для всіх, українське для тих, у кого Telegram українською
    for lang, code in (("en", None), ("uk", "uk")):
        i18n.use(lang)
        names = ("today", "inbox", "upcoming", "timer", "go", "stop", "log", "report", "ai", "todoist", "lang", "help")
        await bot.set_my_commands([BotCommand(command=c, description=t("cmd_" + c)) for c in names], language_code=code)
