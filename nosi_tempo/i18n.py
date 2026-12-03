"""Тексти бота українською та англійською.

Мова поточного користувача лежить у ContextVar: middleware ставить її перед хендлером,
тож t() і форматування в fmt беруть її самі, без протягування lang через усі функції.
"""
from __future__ import annotations

from contextvars import ContextVar

LANGS = ("uk", "en")
DEFAULT = "uk"
_lang: ContextVar[str] = ContextVar("lang", default=DEFAULT)


def use(lang: str | None) -> None:
    _lang.set(lang if lang in LANGS else DEFAULT)


def current() -> str:
    return _lang.get()


def from_telegram(code: str | None) -> str:
    return "uk" if (code or "").lower().startswith("uk") else "en"


def t(key: str, **kw) -> str:
    text = TEXTS[current()].get(key) or TEXTS[DEFAULT][key]
    return text.format(**kw) if kw else text


def both(key: str) -> set[str]:
    """Обидва варіанти тексту: кнопки меню мають спрацьовувати незалежно від мови."""
    return {TEXTS[lang][key] for lang in LANGS}


MONTHS = {
    "uk": ["січ", "лют", "бер", "квіт", "трав", "черв", "лип", "серп", "вер", "жовт", "лист", "груд"],
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
}
WEEKDAYS = {
    "uk": ["пн", "вт", "ср", "чт", "пт", "сб", "нд"],
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
}


def months() -> list[str]:
    return MONTHS[current()]


def weekdays() -> list[str]:
    return WEEKDAYS[current()]


def recur_label(recur: str | None) -> str:
    if not recur:
        return ""
    if recur.startswith("every:"):
        return t("recur_every", n=recur.split(":", 1)[1])
    return t("recur_" + recur) if "recur_" + recur in TEXTS[DEFAULT] else recur


TEXTS: dict[str, dict[str, str]] = {
    "uk": {
        # меню і списки
        "btn_today": "Сьогодні",
        "btn_inbox": "Вхідні",
        "btn_next": "Наступні",
        "btn_timer": "Таймер",
        "btn_report": "Звіт",
        "btn_projects": "Проєкти",
        "view_today": "Сьогодні",
        "view_inbox": "Вхідні",
        "view_upcoming": "Наступні 14 днів",
        "placeholder": "Нова задача",
        "placeholder_ai": "Нова задача або ? питання",
        "todoist_stale": "{err} Показую те, що було збережено раніше.",
        "project_fallback": "проєкт",
        "empty_today": "На сьогодні нічого. Напиши задачу — і вона тут зʼявиться, якщо додати «сьогодні».",
        "empty_inbox": "Вхідні порожні. Будь-яке повідомлення без #проєкту потрапляє сюди.",
        "empty_upcoming": "На найближчі два тижні нічого не заплановано.",
        "empty_project": "У проєкті немає відкритих задач.",
        "and_more": "…і ще {n}",
        "no_projects": "Проєктів ще немає. Додай задачу з #назвою — проєкт створиться сам.",
        "projects_title": "Проєкти",
        # картка задачі
        "btn_done": "Готово",
        "btn_undo": "Повернути",
        "btn_go": "Старт таймера",
        "btn_today_short": "Сьогодні",
        "btn_tomorrow": "Завтра",
        "btn_plus7": "+7 днів",
        "btn_nodate": "Без дати",
        "btn_priority": "Пріоритет {p}",
        "btn_rename": "Перейменувати",
        "btn_delete": "Видалити",
        "btn_back": "До списку",
        "card_when": "Коли: {due}",
        "card_at": " о {time}",
        "card_repeat": "Повтор: {r}",
        "card_project": "Проєкт: {p}",
        "card_inbox": "Вхідні",
        "card_priority": "Пріоритет: {p}",
        "card_tracked": "Витрачено: {d}",
        "card_synced": "Синхронізовано з Todoist",
        "card_done": "Виконано.",
        "added": "Додано",
        "task_gone": "Задачу вже видалено.",
        "next_time": "Наступного разу: {day}",
        "done": "Готово",
        "deleted": "Видалено",
        "rename_prompt": "Нова назва для «{title}»:",
        "reminder": "Час: <b>{title}</b>",
        # таймер і звіт
        "today_total": "Сьогодні разом: {d}",
        "since": "з {time}",
        "btn_stop": "Стоп",
        "btn_refresh": "Оновити",
        "timer_idle": "Таймер не запущено.\n{total}\n\nЗапусти: <code>/go назва #проєкт</code>",
        "timer_recent": "\nабо продовж одне з останніх:",
        "timer_started": "Таймер пішов",
        "timer_not_running": "Таймер і так не йде.",
        "stopped": "Зупинено: <b>{title}</b>, {d}.",
        "log_format": "Формат: <code>/log 45m назва #проєкт</code> або <code>/log 1:30 рев'ю</code>",
        "logged": "Записано {d}: <b>{title}</b>{tail}.",
        "logged_in": " у #{p}",
        "logged_short": "Записано {d}",
        "report_empty": "За останні 7 днів часу не записано. Запусти таймер з картки задачі або через /go.",
        "report_week": "Тиждень",
        "report_projects": "Проєкти",
        "report_days": "Дні",
        "report_top": "Найбільше часу",
        "untitled": "Без назви",
        "no_project": "Без проєкту",
        "project_default": "Проєкт",
        # довідка
        "help": """<b>Nosi Tempo</b> — задачі й облік часу.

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

<b>Todoist</b>
/todoist — підключити: задачі синхронізуються в обидва боки

/lang — мова: українська або англійська
""",
        "help_ai_on": """
<b>Асистент</b> — повідомлення зі знаком питання на початку:
<code>? що мені зробити першим сьогодні</code>
/ai — моделі й ключі, /forget — очистити памʼять розмови""",
        "help_ai_off": """
/ai — підключити асистента зі своїм API-ключем""",
        "lang_prompt": "Обери мову / Choose a language:",
        "lang_set": "Готово, тепер українською.",
        # асистент
        "offer": """Можна підключити асистента: він бачить твої задачі й час, підкаже, з чого почати, і сам розпише план.

Для цього потрібен твій власний API-ключ. У Gemini він безкоштовний. Ключ зберігається зашифрованим і використовується лише для твоїх запитів.

Не зараз — без проблем, підключити можна будь-коли командою /ai.""",
        "connect_provider": "Підключити {name}",
        "not_now": "Не зараз",
        "ai_pick": "Обери, чий ключ додати:",
        "ai_current": "Зараз відповідає <b>{name}</b>.\n\nНатисни на модель, щоб відповідала вона.",
        "ai_delete_key": "Видалити ключ",
        "ai_skip": "Добре. Якщо передумаєш — /ai.",
        "ai_add_steps": "<b>{name}</b>, {price}.\n\n1. Відкрий {url} і створи ключ.\n"
        "2. Надішли його сюди одним повідомленням.\n\nПовідомлення з ключем я одразу видалю з чату.",
        "cancel": "Скасувати",
        "ai_key_deleted": "Ключ {name} видалено",
        "ai_key_rejected": "{name} не прийняв цей ключ. Перевір його і надішли ще раз.",
        "ai_key_unchecked": " Перевірити його зараз не вдалося, тож якщо щось не так — /ai.",
        "ai_connected": "Готово, підключено {name}.{note}\n\nПиши питання зі знаком <code>?</code> на початку, "
        "наприклад:\n<code>? з чого мені почати сьогодні</code>",
        "forgot": "Памʼять розмови очищено.",
        "thinking": "Думаю…",
        "ai_failed": "Щось пішло не так. Спробуй ще раз трохи згодом.",
        "ai_added": "Додано:",
        "ai_not_connected": "Асистент не підключений. Додай свій ключ командою /ai.",
        "ai_busy": "{name} зараз перевантажений і не відповідає. Спробуй за кілька хвилин.",
        "ai_done": "Готово.",
        "price_free": "безкоштовний ліміт",
        "price_paid": "оплата за використання",
        "ctx_now": "Зараз {now} ({tz}), {wd}.",
        "ctx_open": "Відкриті задачі ({n}):",
        "ctx_none": "- немає",
        "ctx_timer": "Таймер іде: «{title}», вже {d}.",
        "ctx_no_timer": "Таймер зараз не запущено.",
        "ctx_week": "Час за 7 днів: {d}.",
        "system": """Ти — помічник у Telegram-боті Nosi Tempo: задачі та облік часу користувача.
Відповідай українською, коротко і по суті, без зайвих вступів. Форматування: звичайний текст,
можна короткі списки з дефісом. Не вигадуй задач чи цифр, яких немає в даних нижче.

Якщо користувач просить створити задачі (або план, який варто записати), додай у кінці
відповіді по одному рядку на задачу у форматі:
ADD: <назва> <дата/час словами> #<проєкт> !<1-4>
Наприклад: ADD: Підготувати звіт завтра о 10:00 #робота !2
Дата, проєкт і пріоритет необовʼязкові. Не пиши ADD-рядків, якщо про це не просили.

Дані користувача:
{context}
""",
        # Todoist
        "td_off": "<b>Todoist</b> не підключено.\n\nПісля підключення задачі з Todoist зʼявляться в «Сьогодні», "
        "«Вхідні», «Наступні» і в проєктах, а все, що ти робиш тут (готово, дата, пріоритет, нова задача), "
        "піде назад у Todoist.",
        "td_connect": "Підключити Todoist",
        "td_ok": "Синхронізація працює.",
        "td_on": "<b>Todoist</b> підключено. Відкритих задач з Todoist: {n}.\n{status}",
        "td_refresh": "Оновити зараз",
        "td_disconnect": "Відключити Todoist",
        "td_steps": "<b>Підключення Todoist</b>\n\n1. Відкрий {url}\n   (Налаштування → Інтеграції → Для розробників).\n"
        "2. Скопіюй «Токен API» і надішли його сюди одним повідомленням.\n\n"
        "Повідомлення з токеном я одразу видалю з чату, а сам токен зберігаю зашифрованим.",
        "td_refreshed": "Оновлено",
        "td_disconnected": "Todoist відключено",
        "td_token_rejected": "Todoist не прийняв цей токен. Перевір його і надішли ще раз.",
        "td_unreachable": "Не вдалося достукатися до Todoist. Спробуй надіслати токен трохи згодом.",
        "td_first_sync_failed": "Токен збережено, але перша синхронізація не вдалася: {err}",
        "td_connected": "Готово, Todoist підключено. Підтягнув відкритих задач: {n}.\n\n"
        "Тепер вони є в «Сьогодні», «Вхідні» і «Наступні», а нові задачі з бота теж ідуть у Todoist.",
        "td_bad_token": "Todoist не прийняв токен. Підключи його заново: /todoist",
        "td_http": "Todoist відповів помилкою {status}. Спробуй трохи згодом.",
        "td_down": "Todoist зараз недоступний. Спробуй трохи згодом.",
        # форматування
        "dur_hm": "{h} год {m} хв",
        "dur_h": "{h} год",
        "dur_m": "{m} хв",
        "dur_lt1": "менше 1 хв",
        "dur_0": "0 хв",
        "day_today": "сьогодні",
        "day_tomorrow": "завтра",
        "day_yesterday": "вчора",
        "overdue": "прострочено: {due}",
        "recur_daily": "щодня",
        "recur_weekdays": "по буднях",
        "recur_weekly": "щотижня",
        "recur_monthly": "щомісяця",
        "recur_every": "кожні {n} дн.",
        # меню команд
        "cmd_today": "Задачі на сьогодні",
        "cmd_inbox": "Вхідні",
        "cmd_upcoming": "Наступні 14 днів",
        "cmd_timer": "Таймер",
        "cmd_go": "Запустити таймер: /go назва #проєкт",
        "cmd_stop": "Зупинити таймер",
        "cmd_log": "Дописати час: /log 45m назва",
        "cmd_report": "Звіт за тиждень",
        "cmd_ai": "Асистент: підключити або налаштувати",
        "cmd_todoist": "Синхронізація з Todoist",
        "cmd_lang": "Мова / Language",
        "cmd_help": "Як користуватися",
    },
    "en": {
        "btn_today": "Today",
        "btn_inbox": "Inbox",
        "btn_next": "Upcoming",
        "btn_timer": "Timer",
        "btn_report": "Report",
        "btn_projects": "Projects",
        "view_today": "Today",
        "view_inbox": "Inbox",
        "view_upcoming": "Next 14 days",
        "placeholder": "New task",
        "placeholder_ai": "New task or ? question",
        "todoist_stale": "{err} Showing what was saved before.",
        "project_fallback": "project",
        "empty_today": "Nothing for today. Write a task with “today” and it will show up here.",
        "empty_inbox": "Inbox is empty. Any message without a #project lands here.",
        "empty_upcoming": "Nothing planned for the next two weeks.",
        "empty_project": "No open tasks in this project.",
        "and_more": "…and {n} more",
        "no_projects": "No projects yet. Add a task with a #name and the project is created for you.",
        "projects_title": "Projects",
        "btn_done": "Done",
        "btn_undo": "Reopen",
        "btn_go": "Start timer",
        "btn_today_short": "Today",
        "btn_tomorrow": "Tomorrow",
        "btn_plus7": "+7 days",
        "btn_nodate": "No date",
        "btn_priority": "Priority {p}",
        "btn_rename": "Rename",
        "btn_delete": "Delete",
        "btn_back": "Back to list",
        "card_when": "When: {due}",
        "card_at": " at {time}",
        "card_repeat": "Repeats: {r}",
        "card_project": "Project: {p}",
        "card_inbox": "Inbox",
        "card_priority": "Priority: {p}",
        "card_tracked": "Tracked: {d}",
        "card_synced": "Synced with Todoist",
        "card_done": "Completed.",
        "added": "Added",
        "task_gone": "This task was already deleted.",
        "next_time": "Next time: {day}",
        "done": "Done",
        "deleted": "Deleted",
        "rename_prompt": "New title for “{title}”:",
        "reminder": "Time for: <b>{title}</b>",
        "today_total": "Today in total: {d}",
        "since": "since {time}",
        "btn_stop": "Stop",
        "btn_refresh": "Refresh",
        "timer_idle": "No timer running.\n{total}\n\nStart one: <code>/go title #project</code>",
        "timer_recent": "\nor continue a recent one:",
        "timer_started": "Timer started",
        "timer_not_running": "No timer is running.",
        "stopped": "Stopped: <b>{title}</b>, {d}.",
        "log_format": "Format: <code>/log 45m title #project</code> or <code>/log 1:30 review</code>",
        "logged": "Logged {d}: <b>{title}</b>{tail}.",
        "logged_in": " in #{p}",
        "logged_short": "Logged {d}",
        "report_empty": "No time logged in the last 7 days. Start a timer from a task card or with /go.",
        "report_week": "Week",
        "report_projects": "Projects",
        "report_days": "Days",
        "report_top": "Most time",
        "untitled": "Untitled",
        "no_project": "No project",
        "project_default": "Project",
        "help": """<b>Nosi Tempo</b>: tasks and time tracking.

<b>Add a task</b> by just writing it:
<code>Call mom tomorrow at 18:00 #home !1</code>
<code>Weekly report every friday #work</code>
<code>Gym every 2 days</code>
Dates: today, tomorrow, fri, 12.11, in 3 days. Repeats: daily, weekdays, weekly, monthly.

<b>Time</b>
/go title #project — start a timer
/stop — stop it
/log 45m title #project — add time manually
/report — weekly report

<b>Todoist</b>
/todoist — connect it: tasks sync both ways

/lang — language: English or Ukrainian
""",
        "help_ai_on": """
<b>Assistant</b>: start a message with a question mark:
<code>? what should I do first today</code>
/ai — models and keys, /forget — clear the conversation""",
        "help_ai_off": """
/ai — connect the assistant with your own API key""",
        "lang_prompt": "Choose a language / Обери мову:",
        "lang_set": "Done, English it is.",
        "offer": """You can connect an assistant: it sees your tasks and time, suggests where to start and writes a plan for you.

It needs your own API key. Gemini's is free. The key is stored encrypted and used only for your requests.

Not now? No problem, you can connect it any time with /ai.""",
        "connect_provider": "Connect {name}",
        "not_now": "Not now",
        "ai_pick": "Choose which key to add:",
        "ai_current": "<b>{name}</b> is answering now.\n\nTap a model to switch to it.",
        "ai_delete_key": "Remove key",
        "ai_skip": "OK. If you change your mind, use /ai.",
        "ai_add_steps": "<b>{name}</b>, {price}.\n\n1. Open {url} and create a key.\n"
        "2. Send it here in one message.\n\nI'll delete the message with the key right away.",
        "cancel": "Cancel",
        "ai_key_deleted": "{name} key removed",
        "ai_key_rejected": "{name} didn't accept this key. Check it and send it again.",
        "ai_key_unchecked": " I couldn't verify it right now, so if something's off, use /ai.",
        "ai_connected": "Done, {name} is connected.{note}\n\nStart a question with <code>?</code>, "
        "for example:\n<code>? where should I start today</code>",
        "forgot": "Conversation memory cleared.",
        "thinking": "Thinking…",
        "ai_failed": "Something went wrong. Please try again a bit later.",
        "ai_added": "Added:",
        "ai_not_connected": "The assistant isn't connected. Add your key with /ai.",
        "ai_busy": "{name} is overloaded and not answering. Try again in a few minutes.",
        "ai_done": "Done.",
        "price_free": "free tier",
        "price_paid": "pay as you go",
        "ctx_now": "Now {now} ({tz}), {wd}.",
        "ctx_open": "Open tasks ({n}):",
        "ctx_none": "- none",
        "ctx_timer": "Timer running: “{title}”, {d} so far.",
        "ctx_no_timer": "No timer running.",
        "ctx_week": "Time in the last 7 days: {d}.",
        "system": """You are the assistant in Nosi Tempo, a Telegram bot for the user's tasks and time tracking.
Reply in English, briefly and to the point, without long intros. Format: plain text,
short dash lists are fine. Never make up tasks or numbers that aren't in the data below.

If the user asks you to create tasks (or a plan worth saving), end your reply with
one line per task in this format:
ADD: <title> <date/time in words> #<project> !<1-4>
For example: ADD: Prepare the report tomorrow at 10:00 #work !2
Date, project and priority are optional. Don't write ADD lines unless asked.

User data:
{context}
""",
        "td_off": "<b>Todoist</b> isn't connected.\n\nOnce connected, your Todoist tasks show up in Today, Inbox, "
        "Upcoming and projects, and everything you do here (done, date, priority, new task) goes back to Todoist.",
        "td_connect": "Connect Todoist",
        "td_ok": "Sync is working.",
        "td_on": "<b>Todoist</b> is connected. Open Todoist tasks: {n}.\n{status}",
        "td_refresh": "Sync now",
        "td_disconnect": "Disconnect Todoist",
        "td_steps": "<b>Connect Todoist</b>\n\n1. Open {url}\n   (Settings → Integrations → Developer).\n"
        "2. Copy the “API token” and send it here in one message.\n\n"
        "I'll delete the message with the token right away and store the token encrypted.",
        "td_refreshed": "Synced",
        "td_disconnected": "Todoist disconnected",
        "td_token_rejected": "Todoist didn't accept this token. Check it and send it again.",
        "td_unreachable": "Couldn't reach Todoist. Try sending the token a bit later.",
        "td_first_sync_failed": "Token saved, but the first sync failed: {err}",
        "td_connected": "Done, Todoist is connected. Open tasks pulled in: {n}.\n\n"
        "They're now in Today, Inbox and Upcoming, and new tasks from the bot go to Todoist too.",
        "td_bad_token": "Todoist didn't accept the token. Connect it again: /todoist",
        "td_http": "Todoist returned error {status}. Try again a bit later.",
        "td_down": "Todoist is unavailable right now. Try again a bit later.",
        "dur_hm": "{h} h {m} min",
        "dur_h": "{h} h",
        "dur_m": "{m} min",
        "dur_lt1": "under 1 min",
        "dur_0": "0 min",
        "day_today": "today",
        "day_tomorrow": "tomorrow",
        "day_yesterday": "yesterday",
        "overdue": "overdue: {due}",
        "recur_daily": "daily",
        "recur_weekdays": "weekdays",
        "recur_weekly": "weekly",
        "recur_monthly": "monthly",
        "recur_every": "every {n} days",
        "cmd_today": "Today's tasks",
        "cmd_inbox": "Inbox",
        "cmd_upcoming": "Next 14 days",
        "cmd_timer": "Timer",
        "cmd_go": "Start a timer: /go title #project",
        "cmd_stop": "Stop the timer",
        "cmd_log": "Add time: /log 45m title",
        "cmd_report": "Weekly report",
        "cmd_ai": "Assistant: connect or configure",
        "cmd_todoist": "Sync with Todoist",
        "cmd_lang": "Language / Мова",
        "cmd_help": "How to use",
    },
}
