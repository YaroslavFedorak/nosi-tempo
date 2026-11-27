from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from datetime import date, timedelta
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.enums import ChatType, ContentType
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    TelegramObject,
)

from . import ai, fmt
from .config import Settings
from .db import Store, now
from .fmt import h, short
from .parse import parse_duration, parse_task, recur_label, split_project

log = logging.getLogger(__name__)
router = Router()
# бот особистий: у групах мовчить, щоб чужі повідомлення не ставали задачами
router.message.filter(F.chat.type == ChatType.PRIVATE)

BTN_TODAY, BTN_INBOX, BTN_NEXT = "Сьогодні", "Вхідні", "Наступні"
BTN_TIMER, BTN_REPORT, BTN_PROJECTS = "Таймер", "Звіт", "Проєкти"
MENU_BUTTONS = {BTN_TODAY, BTN_INBOX, BTN_NEXT, BTN_TIMER, BTN_REPORT, BTN_PROJECTS}
LIST_VIEWS = ("today", "inbox", "upcoming")
VIEW_TITLES = {"today": "Сьогодні", "inbox": "Вхідні", "upcoming": "Наступні 14 днів"}
MAX_LOG = 24 * 3600
TEXT_LIMIT = 3500  # запас до ліміту Telegram у 4096 символів
SORRY = "Щось пішло не так. Спробуй ще раз трохи згодом."

HELP = """<b>Nosi Tempo</b> — задачі й облік часу.

<b>Додати задачу</b> — просто напиши її:
<code>Подзвонити мамі завтра о 18:00 #дім !1</code>
<code>Звіт щоп'ятниці #робота</code>
<code>Спортзал кожні 2 дні</code>
Дати: сьогодні, завтра, пт, 12.11, через 3 дні. Повтори: щодня, по буднях, щотижня, щомісяця.

<b>Час</b>
/go назва #проєкт — запустити таймер
/stop — зупинити
/log 45m назва #проєкт — дописати час вручну
/report — звіт за тиждень
"""

HELP_AI_ON = """
<b>Асистент</b> — повідомлення зі знаком питання на початку:
<code>? що мені зробити першим сьогодні</code>
/ai — моделі й ключі, /forget — очистити памʼять розмови"""

HELP_AI_OFF = """
/ai — підключити асистента зі своїм API-ключем"""

OFFER = """Можна підключити асистента: він бачить твої задачі й час, підкаже, з чого почати, і сам розпише план.

Для цього потрібен твій власний API-ключ. У Gemini він безкоштовний. Ключ зберігається зашифрованим і використовується лише для твоїх запитів.

Не зараз — без проблем, підключити можна будь-коли командою /ai."""

COMMANDS = [
    BotCommand(command="today", description="Задачі на сьогодні"),
    BotCommand(command="inbox", description="Вхідні"),
    BotCommand(command="upcoming", description="Наступні 14 днів"),
    BotCommand(command="projects", description="Проєкти"),
    BotCommand(command="timer", description="Таймер"),
    BotCommand(command="go", description="Запустити таймер: /go назва #проєкт"),
    BotCommand(command="stop", description="Зупинити таймер"),
    BotCommand(command="log", description="Дописати час: /log 45m назва"),
    BotCommand(command="report", description="Звіт за тиждень"),
    BotCommand(command="ai", description="Асистент: підключити або налаштувати"),
    BotCommand(command="help", description="Як користуватися"),
]

Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]


class Users(BaseMiddleware):
    # кожен, хто пише боту, отримує свій запис у базі; сховище береться з даних диспетчера

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return None
        store: Store = data["store"]
        await store.ensure_user(user.id, user.full_name or "")
        return await handler(event, data)


class LeaveInput(BaseMiddleware):
    # команда, кнопка меню чи інлайн-кнопка означають, що нову назву або ключ людина вже не вводить:
    # інакше наступне звичайне повідомлення перейменувало б задачу чи пішло б як API-ключ

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        state: FSMContext | None = data.get("state")
        if state is not None and await state.get_state() is not None and _leaves_input(event):
            await state.clear()
        return await handler(event, data)


def _leaves_input(event: TelegramObject) -> bool:
    if isinstance(event, CallbackQuery):
        return True
    text = getattr(event, "text", None) or ""
    return text.startswith("/") or text in MENU_BUTTONS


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
    n: int = 0  # для «again» — id запису часу, який продовжуємо


class AiCb(CallbackData, prefix="ai"):
    action: str
    provider: str = ""


class Rename(StatesGroup):
    title = State()


class AddKey(StatesGroup):
    key = State()


def to_int(value: str, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def tlen(text: str) -> int:
    # Telegram рахує довжину в UTF-16: емодзі займають два символи
    return len(text.encode("utf-16-le")) // 2


async def has_ai(store: Store, uid: int) -> bool:
    return bool(await store.ai_key_providers(uid))


def main_kb(ai_on: bool) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=BTN_TODAY), KeyboardButton(text=BTN_INBOX), KeyboardButton(text=BTN_NEXT)],
        [KeyboardButton(text=BTN_TIMER), KeyboardButton(text=BTN_REPORT), KeyboardButton(text=BTN_PROJECTS)],
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder="Нова задача або ? питання" if ai_on else "Нова задача",
    )


def ikb(rows: list[list[tuple[str, CallbackData]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, callback_data=cb.pack()) for text, cb in row] for row in rows if row
        ]
    )


async def render_list(store: Store, uid: int, view: str, pid: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    if view not in (*LIST_VIEWS, "project"):
        view = "today"
    title = VIEW_TITLES.get(view, "")
    if view == "project":
        projects = {p["id"]: p["name"] for p in await store.projects(uid)}
        title = f"#{projects[pid]}" if pid in projects else "Проєкт"
    tasks = await store.tasks(uid, view, pid or None)
    today = store.today()

    if not tasks:
        empty = {
            "today": "На сьогодні нічого. Напиши задачу — і вона тут зʼявиться, якщо додати «сьогодні».",
            "inbox": "Вхідні порожні. Будь-яке повідомлення без #проєкту потрапляє сюди.",
            "upcoming": "На найближчі два тижні нічого не заплановано.",
        }.get(view, "У проєкті немає відкритих задач.")
        text = f"<b>{h(title)}</b>\n\n{empty}"
    else:
        # список обрізаємо за довжиною, а не лише за кількістю: кілька довгих назв перевищили б ліміт Telegram
        lines, budget = [], TEXT_LIMIT
        for i, t in enumerate(tasks[:30]):
            line = fmt.task_line(t, today, i + 1)
            if len(line) + 1 > budget:
                break
            lines.append(line)
            budget -= len(line) + 1
        more = f"\n\n…і ще {len(tasks) - len(lines)}" if len(tasks) > len(lines) else ""
        text = f"<b>{h(title)}</b>  {len(tasks)}\n\n" + "\n".join(lines) + more

    rows: list[list[tuple[str, CallbackData]]] = []
    for i, t in enumerate(tasks[:15]):
        rows.append(
            [
                (f"{i + 1}. {short(t['title'], 26)}", TaskCb(action="open", id=t["id"], view=view)),
                ("Готово", TaskCb(action="ldone", id=t["id"], view=view, arg=str(pid))),
            ]
        )
    rows.append([(name, ListCb(view=v)) for v, name in zip(LIST_VIEWS, (BTN_TODAY, BTN_INBOX, BTN_NEXT)) if v != view])
    return text, ikb(rows)


def task_card(task: dict, today: date, view: str) -> tuple[str, InlineKeyboardMarkup]:
    lines = [f"<b>{h(task['title'])}</b>"]
    if task["due_date"]:
        due = fmt.day(task["due_date"], today) + (f" о {task['due_time']}" if task["due_time"] else "")
        lines.append(f"Коли: {h(due)}")
    if task["recur"]:
        lines.append(f"Повтор: {h(recur_label(task['recur']))}")
    lines.append(f"Проєкт: {'#' + h(task['project']) if task['project'] else 'Вхідні'}")
    lines.append(f"Пріоритет: {task['priority']}")
    if task["tracked"]:
        lines.append(f"Витрачено: {h(fmt.duration(task['tracked']))}")
    if task["notes"]:
        lines.append(f"\n{h(task['notes'])}")
    if task["done_at"]:
        lines.append("\nВиконано.")

    tid = task["id"]

    def cb(action: str, arg: str = "") -> TaskCb:
        return TaskCb(action=action, id=tid, arg=arg, view=view)

    # з картки, відкритої в проєкті, повертаємось у той самий проєкт, а не в порожній «#проєкт»
    if view == "project" and task["project_id"]:
        back = ListCb(view="project", pid=task["project_id"])
    else:
        back = ListCb(view=view if view in LIST_VIEWS else "today")

    first = [("Повернути", cb("undo"))] if task["done_at"] else [("Готово", cb("done")), ("Старт таймера", cb("go"))]
    rows = [
        first,
        [("Сьогодні", cb("due", "0")), ("Завтра", cb("due", "1")), ("+7 днів", cb("due", "7")), ("Без дати", cb("due", "x"))],
        [("Пріоритет " + str(p), cb("pri", str(p))) for p in (1, 2, 3, 4) if p != task["priority"]],
        [("Перейменувати", cb("ren")), ("Видалити", cb("del"))],
        [("До списку", back)],
    ]
    return "\n".join(lines), ikb(rows)


async def render_timer(store: Store, uid: int, note: str = "") -> tuple[str, InlineKeyboardMarkup]:
    running = await store.running(uid)
    report = await store.report(uid, 1)
    head = f"{note}\n\n" if note else ""
    today_total = f"Сьогодні разом: {h(fmt.duration(report['total']))}"
    if running:
        elapsed = now() - running["started_at"]
        started = store.local(running["started_at"]).strftime("%H:%M")
        project = f"\n#{h(running['project'])}" if running["project"] else ""
        text = (
            f"{head}<b>{h(running['title'])}</b>{project}\n\n"
            f"<code>{fmt.clock(elapsed)}</code>  з {started}\n\n{today_total}"
        )
        return text, ikb([[("Стоп", TimerCb(action="stop")), ("Оновити", TimerCb(action="show"))]])

    recent = await store.recent_titles(uid, 5)
    text = f"{head}Таймер не запущено.\n{today_total}\n\nЗапусти: <code>/go назва #проєкт</code>"
    if recent:
        text += "\nабо продовж одне з останніх:"
    rows = [
        [(short(r["title"], 40) + (f"  #{short(r['project'], 16)}" if r["project"] else ""), TimerCb(action="again", n=r["id"]))]
        for r in recent
    ]
    return text, ikb(rows)


async def render_report(store: Store, uid: int, days: int = 7) -> str:
    r = await store.report(uid, days)
    if not r["total"]:
        return "За останні 7 днів часу не записано. Запусти таймер з картки задачі або через /go."
    top = r["by_project"][0]["seconds"]
    lines = [f"<b>Тиждень</b>  {h(fmt.duration(r['total']))}", "", "<b>Проєкти</b>", "<pre>"]
    for row in r["by_project"][:15]:
        name = f"{short(row['name'], 16):<16}"
        lines.append(f"{h(name)} {fmt.bar(row['seconds'], top, 10)} {h(fmt.duration(row['seconds']))}")
    lines += ["</pre>", "<b>Дні</b>", "<pre>"]
    peak = max(d["seconds"] for d in r["by_day"]) or 1
    for d in r["by_day"]:
        day = date.fromisoformat(d["date"])
        label = f"{fmt.WEEKDAYS_SHORT[day.weekday()]} {day.day:>2}"
        spent = h(fmt.duration(d["seconds"])) if d["seconds"] else ""
        lines.append(f"{label}  {fmt.bar(d['seconds'], peak, 12)} {spent}".rstrip())
    lines.append("</pre>")
    if r["by_task"]:
        lines.append("<b>Найбільше часу</b>")
        for row in r["by_task"][:5]:
            lines.append(f"{h(short(row['name'], 40))} — {h(fmt.duration(row['seconds']))}")
    return "\n".join(lines)


async def edit_or_send(cq: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
    msg = cq.message
    # повідомлення може бути недоступним (давнє) або взагалі відсутнім — тоді просто надсилаємо нове
    if isinstance(msg, Message):
        try:
            await msg.edit_text(text, reply_markup=kb)
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc):
                return
    chat_id = msg.chat.id if msg is not None else cq.from_user.id
    await cq.bot.send_message(chat_id, text, reply_markup=kb)


async def replace(message: Message, text: str) -> None:
    try:
        await message.edit_text(text)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            await message.answer(text)


async def send_help(message: Message, store: Store) -> None:
    ai_on = await has_ai(store, message.from_user.id)
    await message.answer(HELP + (HELP_AI_ON if ai_on else HELP_AI_OFF), reply_markup=main_kb(ai_on))


def provider_rows(providers: list[str]) -> list[list[tuple[str, CallbackData]]]:
    return [[(f"Підключити {ai.LABELS[p]}", AiCb(action="add", provider=p))] for p in providers]


@router.message(CommandStart())
async def on_start(message: Message, state: FSMContext, store: Store) -> None:
    await state.clear()
    await send_help(message, store)
    uid = message.from_user.id
    if not await store.ai_offered(uid) and not await has_ai(store, uid):
        await store.mark_ai_offered(uid)
        rows = provider_rows(list(ai.LABELS)) + [[("Не зараз", AiCb(action="skip"))]]
        await message.answer(OFFER, reply_markup=ikb(rows))


@router.message(Command("help"))
async def on_help(message: Message, store: Store) -> None:
    await send_help(message, store)


@router.message(Command("today"))
@router.message(F.text == BTN_TODAY)
async def on_today(message: Message, store: Store) -> None:
    text, kb = await render_list(store, message.from_user.id, "today")
    await message.answer(text, reply_markup=kb)


@router.message(Command("inbox"))
@router.message(F.text == BTN_INBOX)
async def on_inbox(message: Message, store: Store) -> None:
    text, kb = await render_list(store, message.from_user.id, "inbox")
    await message.answer(text, reply_markup=kb)


@router.message(Command("upcoming"))
@router.message(F.text == BTN_NEXT)
async def on_upcoming(message: Message, store: Store) -> None:
    text, kb = await render_list(store, message.from_user.id, "upcoming")
    await message.answer(text, reply_markup=kb)


@router.message(Command("projects"))
@router.message(F.text == BTN_PROJECTS)
async def on_projects(message: Message, store: Store) -> None:
    projects = await store.projects(message.from_user.id)
    if not projects:
        await message.answer("Проєктів ще немає. Додай задачу з #назвою — проєкт створиться сам.")
        return
    rows = [[(f"#{short(p['name'], 28)}  {p['open']}", ListCb(view="project", pid=p["id"]))] for p in projects[:50]]
    await message.answer("<b>Проєкти</b>", reply_markup=ikb(rows))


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
        await cq.answer("Цієї задачі вже немає.", show_alert=True)
        return

    today = store.today()
    note = None
    if action in ("done", "ldone"):
        task = await store.complete_task(uid, tid)
        note = f"Наступного разу: {fmt.day(task['due_date'], today)}" if task["recur"] else "Готово"
        if action == "ldone":
            text, kb = await render_list(store, uid, view, to_int(callback_data.arg))
            await edit_or_send(cq, text, kb)
            await cq.answer(note)
            return
    elif action == "undo":
        task = await store.reopen_task(uid, tid)
    elif action == "go":
        running = await store.running(uid)
        if running and running["task_id"] == tid:
            note = "Таймер уже йде"  # повторне натискання не ділить запис на два
        else:
            await store.start(uid, task_id=tid)
            note = f"«{short(running['title'], 40)}» зупинено, таймер пішов" if running else "Таймер пішов"
        text, kb = await render_timer(store, uid)
        await edit_or_send(cq, text, kb)
        await cq.answer(note)
        return
    elif action == "due":
        if callback_data.arg == "x":
            task = await store.update_task(uid, tid, due_date=None, due_time=None, recur=None)
        elif callback_data.arg in ("0", "1", "7"):
            due = today + timedelta(days=int(callback_data.arg))
            task = await store.update_task(uid, tid, due_date=due.isoformat())
    elif action == "pri":
        if callback_data.arg in ("1", "2", "3", "4"):
            task = await store.update_task(uid, tid, priority=int(callback_data.arg))
    elif action == "del":
        await store.delete_task(uid, tid)
        if view == "project" and task["project_id"]:
            text, kb = await render_list(store, uid, "project", task["project_id"])
        else:
            text, kb = await render_list(store, uid, view if view in LIST_VIEWS else "today")
        await edit_or_send(cq, text, kb)
        await cq.answer("Видалено")
        return
    elif action == "ren":
        await state.set_state(Rename.title)
        await state.update_data(task_id=tid, view=view)
        await cq.bot.send_message(
            cq.from_user.id,
            f"Нова назва для «{h(task['title'])}»:",
            reply_markup=ikb([[("Скасувати", TaskCb(action="open", id=tid, view=view))]]),
        )
        await cq.answer()
        return

    text, kb = task_card(task, today, view)
    await edit_or_send(cq, text, kb)
    await cq.answer(note)


@router.message(Rename.title, F.text)
async def on_rename(message: Message, state: FSMContext, store: Store) -> None:
    data = await state.get_data()
    await state.clear()
    title = message.text.strip()[:300]
    task = await store.update_task(message.from_user.id, data.get("task_id", 0), title=title)
    if not task:
        await message.answer("Цієї задачі вже немає.")
        return
    text, kb = task_card(task, store.today(), data.get("view", "today"))
    await message.answer("Перейменовано\n\n" + text, reply_markup=kb)


@router.message(Command("timer"))
@router.message(F.text == BTN_TIMER)
async def on_timer(message: Message, store: Store) -> None:
    text, kb = await render_timer(store, message.from_user.id)
    await message.answer(text, reply_markup=kb)


@router.message(Command("go"))
async def on_go(message: Message, command: CommandObject, store: Store) -> None:
    uid = message.from_user.id
    note = ""
    if (command.args or "").strip():
        title, project = split_project(command.args)
        prev = await store.stop(uid)
        await store.start(uid, title=title, project=project)
        if prev:
            spent = fmt.duration(prev["stopped_at"] - prev["started_at"])
            note = f"Попередній зупинено: <b>{h(prev['title'])}</b>, {h(spent)}."
    text, kb = await render_timer(store, uid, note)
    await message.answer(text, reply_markup=kb)


@router.message(Command("stop"))
async def on_stop(message: Message, store: Store) -> None:
    entry = await store.stop(message.from_user.id)
    if not entry:
        await message.answer("Таймер і так не йде.")
        return
    spent = fmt.duration(entry["stopped_at"] - entry["started_at"])
    await message.answer(f"Зупинено: <b>{h(entry['title'])}</b>, {h(spent)}.")


@router.message(Command("log"))
async def on_log(message: Message, command: CommandObject, store: Store) -> None:
    rest, project = split_project(command.args or "")
    seconds, title = parse_duration(rest)
    if not seconds:
        await message.answer("Формат: <code>/log 45m назва #проєкт</code> або <code>/log 1:30 рев'ю</code>")
        return
    if seconds > MAX_LOG:
        await message.answer("За один раз можна дописати не більше 24 годин.")
        return
    entry = await store.log(message.from_user.id, title, seconds, project)
    tail = f" у #{h(entry['project'])}" if entry["project"] else ""
    await message.answer(f"Записано {h(fmt.duration(seconds))}: <b>{h(entry['title'])}</b>{tail}.")


@router.callback_query(TimerCb.filter())
async def on_timer_cb(cq: CallbackQuery, callback_data: TimerCb, store: Store) -> None:
    uid = cq.from_user.id
    note = None
    if callback_data.action == "stop":
        entry = await store.stop(uid)
        if entry:
            note = f"Записано {fmt.duration(entry['stopped_at'] - entry['started_at'])}"
    elif callback_data.action == "again":
        entry = await store.entry(uid, callback_data.n)
        if entry:
            await store.start(uid, title=entry["title"], task_id=entry["task_id"], project_id=entry["project_id"])
        else:
            note = "Цього запису вже немає"
    text, kb = await render_timer(store, uid)
    await edit_or_send(cq, text, kb)
    await cq.answer(note)


@router.message(Command("report"))
@router.message(F.text == BTN_REPORT)
async def on_report(message: Message, store: Store) -> None:
    await message.answer(await render_report(store, message.from_user.id))


async def render_ai(store: Store, uid: int) -> tuple[str, InlineKeyboardMarkup]:
    connected = await store.ai_key_providers(uid)
    missing = [p for p in ai.LABELS if p not in connected]
    if not connected:
        text = OFFER.rsplit("\n\n", 1)[0] + "\n\nОбери, чий ключ додати:"
        return text, ikb(provider_rows(missing))

    current = await ai.pick_provider(store, uid)
    rows: list[list[tuple[str, CallbackData]]] = []
    for p in connected:
        mark = "● " if p == current else ""
        rows.append(
            [
                (mark + ai.LABELS[p], AiCb(action="use", provider=p)),
                (f"Видалити {ai.LABELS[p]}", AiCb(action="del", provider=p)),
            ]
        )
    rows += provider_rows(missing)
    text = f"Зараз відповідає <b>{h(ai.LABELS[current])}</b>.\n\nНатисни на модель, щоб відповідала вона."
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
        await edit_or_send(cq, "Добре. Якщо передумаєш — /ai.")
        await cq.answer()
        return
    if action == "add" and provider in ai.LABELS:
        url, price = ai.KEY_HELP[provider]
        await state.set_state(AddKey.key)
        await state.update_data(provider=provider)
        await edit_or_send(
            cq,
            f"<b>{h(ai.LABELS[provider])}</b>, {h(price)}.\n\n"
            f"1. Відкрий {h(url)} і створи ключ.\n"
            "2. Надішли його сюди одним повідомленням.\n\n"
            "Повідомлення з ключем я одразу видалю з чату.",
            ikb([[("Скасувати", AiCb(action="cancel"))]]),
        )
        await cq.answer()
        return
    note = None
    if action == "use" and provider in ai.LABELS:
        await store.set_ai_provider(uid, provider)
    elif action == "del" and provider in ai.LABELS:
        await store.delete_ai_key(uid, provider)
        note = f"Ключ {ai.LABELS[provider]} видалено"
    text, kb = await render_ai(store, uid)
    await edit_or_send(cq, text, kb)
    await cq.answer(note)


async def connect_key(
    message: Message, state: FSMContext, settings: Settings, store: Store, provider: str, key: str
) -> None:
    # ключ не лишаємо в чаті, навіть якщо він виявиться неправильним
    with suppress(TelegramAPIError):
        await message.delete()
    with suppress(TelegramAPIError):
        await message.bot.send_chat_action(message.chat.id, "typing")
    label = ai.LABELS[provider]
    ok = await ai.check_key(settings, provider, key)
    if ok is False:
        await state.set_state(AddKey.key)
        await state.update_data(provider=provider)
        await message.answer(
            f"{h(label)} не прийняв цей ключ. Перевір його і надішли ще раз.",
            reply_markup=ikb([[("Скасувати", AiCb(action="cancel"))]]),
        )
        return
    await state.clear()
    await store.set_ai_key(message.from_user.id, provider, key)
    note = "" if ok else " Перевірити його зараз не вдалося, тож якщо щось не так — /ai."
    await message.answer(
        f"Готово, підключено {h(label)}.{note}\n\n"
        "Пиши питання зі знаком <code>?</code> на початку, наприклад:\n"
        "<code>? з чого мені почати сьогодні</code>",
        reply_markup=main_kb(True),
    )


@router.message(AddKey.key, F.text)
async def on_key(message: Message, state: FSMContext, settings: Settings, store: Store) -> None:
    key = message.text.strip()
    if not ai.looks_like_key(key):
        # схоже на звичайне повідомлення: виходимо з режиму ключа і обробляємо його як завжди
        await state.clear()
        await on_text(message, state, settings, store)
        return
    # ключ Gemini, надісланий після «Підключити Claude», усе одно піде до Gemini
    provider = ai.guess_provider(key) or (await state.get_data()).get("provider")
    await connect_key(message, state, settings, store, provider if provider in ai.LABELS else "gemini", key)


@router.message(Command("forget"))
async def on_forget(message: Message, store: Store) -> None:
    await store.ai_forget(message.from_user.id)
    await message.answer("Памʼять розмови очищено.")


async def keep_typing(bot: Bot, chat_id: int) -> None:
    # статус «друкує» в Telegram гасне через 5 секунд, тому оновлюємо його, поки чекаємо модель
    while True:
        with suppress(TelegramAPIError):
            await bot.send_chat_action(chat_id, "typing")
        await asyncio.sleep(4)


def split_text(text: str, limit: int = TEXT_LIMIT) -> list[str]:
    # ріжемо простий текст по рядках ще до екранування, щоб не розірвати HTML-сутність чи тег
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        while tlen(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            cut = limit // 2
            chunks.append(line[:cut])
            line = line[cut:]
        if tlen(current) + tlen(line) > limit:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return [c.strip() for c in chunks if c.strip()] or ["…"]


async def answer_ai(message: Message, question: str, settings: Settings, store: Store) -> None:
    placeholder = await message.answer("<i>Думаю…</i>")
    typing = asyncio.create_task(keep_typing(message.bot, message.chat.id))
    try:
        result = await ai.ask(settings, store, message.from_user.id, question)
    except ai.AIError as exc:
        await replace(placeholder, h(exc))
        return
    except Exception:
        log.exception("помилка асистента")
        await replace(placeholder, SORRY)
        return
    finally:
        typing.cancel()

    chunks = split_text(result["reply"])
    parts = [h(c) for c in chunks]
    footer, footer_len = "", 0
    if result["added"]:
        titles = [short(t["title"], 100) for t in result["added"]]
        footer += "\n\n<b>Додано:</b>\n" + "\n".join(f"— {h(t)}" for t in titles)
        footer_len += 10 + sum(tlen(t) + 3 for t in titles)
    footer += f"\n\n<i>{h(result['label'])}</i>"
    footer_len += len(result["label"]) + 2
    if tlen(chunks[-1]) + footer_len <= 4000:
        parts[-1] += footer
    else:
        parts.append(footer.strip())
    await replace(placeholder, parts[0])
    for part in parts[1:]:
        await message.answer(part)


# далі — запасні хендлери; вони мають іти останніми


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(message: Message, state: FSMContext, settings: Settings, store: Store) -> None:
    text = message.text.strip()
    uid = message.from_user.id
    if provider := ai.guess_provider(text):
        # це API-ключ: він не повинен стати назвою задачі й лишитися в чаті
        await connect_key(message, state, settings, store, provider, text)
        return
    if text.startswith("?") and await has_ai(store, uid):
        await answer_ai(message, text.lstrip("? ").strip() or text, settings, store)
        return
    task = await store.add_task(uid, parse_task(text, store.today()))
    card, kb = task_card(task, store.today(), "today")
    await message.answer("Додано\n\n" + card, reply_markup=kb)


@router.message(F.text.startswith("/"))
async def on_unknown_command(message: Message) -> None:
    await message.answer("Не знаю такої команди. Що я вмію — у /help.")


MEDIA = {
    ContentType.PHOTO, ContentType.VIDEO, ContentType.DOCUMENT, ContentType.STICKER, ContentType.VOICE,
    ContentType.AUDIO, ContentType.VIDEO_NOTE, ContentType.ANIMATION, ContentType.LOCATION, ContentType.CONTACT,
}


@router.message(F.content_type.in_(MEDIA))
async def on_media(message: Message) -> None:
    await message.answer("Я розумію лише текст: напиши задачу словами або відкрий /help.")


@router.callback_query()
async def on_stale_button(cq: CallbackQuery) -> None:
    # кнопки зі старих версій бота або зіпсовані дані: відповідаємо, щоб кнопка не «висіла»
    await cq.answer("Ця кнопка вже не працює. Відкрий список ще раз.")


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    log.error("Не вдалося обробити оновлення %s", event.update.update_id, exc_info=event.exception)
    with suppress(TelegramAPIError):
        if (cq := event.update.callback_query) is not None:
            await cq.answer(SORRY, show_alert=True)
        elif (msg := event.update.message) is not None:
            await msg.answer(SORRY)
    return True


def reminder_kb(task_id: int) -> InlineKeyboardMarkup:
    return ikb(
        [
            [("Готово", TaskCb(action="done", id=task_id)), ("Старт таймера", TaskCb(action="go", id=task_id))],
            [("Завтра", TaskCb(action="due", id=task_id, arg="1"))],
        ]
    )


async def send_reminders(bot: Bot, store: Store) -> None:
    for task in await store.due_reminders():
        try:
            await bot.send_message(task["user_id"], f"Час: <b>{h(task['title'])}</b>", reply_markup=reminder_kb(task["id"]))
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            return  # решта піде на наступному колі
        except (TelegramNetworkError, TelegramServerError):
            return  # немає звʼязку: нагадування лишаються непозначеними й підуть, щойно мережа повернеться
        except TelegramAPIError as exc:
            # користувач заблокував бота чи видалив чат — більше не намагаємось
            log.info("нагадування для %s не доставлено: %s", task["user_id"], exc)
        await store.mark_reminded(task["id"])


async def reminders(bot: Bot, store: Store, interval: float = 30) -> None:
    while True:
        try:
            await send_reminders(bot, store)
        except asyncio.CancelledError:
            raise
        except Exception:  # помилка не повинна зупиняти цикл
            log.exception("помилка в циклі нагадувань")
        await asyncio.sleep(interval)


def setup(dp: Dispatcher) -> None:
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(Users())
        observer.outer_middleware(LeaveInput())
    dp.include_router(router)


async def set_commands(bot: Bot) -> None:
    # меню команд — зручність, а не умова роботи: без нього бот теж працює
    try:
        await bot.set_my_commands(COMMANDS)
    except TelegramAPIError as exc:
        log.warning("Не вдалося оновити меню команд: %s", exc)
