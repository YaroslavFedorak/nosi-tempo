<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/png/2-transparent/nosi-tempo-lockup-dark.png">
    <img src="brand/png/2-transparent/nosi-tempo-lockup-light.png" alt="Nosi Tempo" width="520">
  </picture>
</p>

A task manager and time tracker as a Telegram bot. Think of a small Todoist and
Toggl Track in one chat, with an optional LLM assistant that can read your tasks and plan with you.
Anyone can use it; every user's data is separate.

The bot speaks Ukrainian.

## Features

**Tasks**
- Natural-language quick add: just send a message.
  `Подзвонити мамі завтра о 18:00 #дім !1` becomes a task due tomorrow at 18:00
  in the project «дім» with priority 1.
- Dates (`завтра`, `пт`, `12.11`, `через 3 дні`), times, projects, priorities.
- Recurring tasks (`щодня`, `по буднях`, `щоп'ятниці`, `кожні 2 дні`): completing one moves
  it to the next date instead of closing it.
- Today (with overdue), Inbox, Upcoming and per-project lists with inline buttons:
  done, reschedule, change priority, rename, delete.
- Reminders sent when a task's time comes.

**Time tracking**
- Start a timer from any task card or with `/go title #project`. Starting a new timer stops
  the running one, so there are never two.
- Manual entries: `/log 45m code review #work`, `/log 1:30 design`.
- `/report`: the week's time by project, by day and by task.

**Assistant (optional)**
- Each user connects their own API key right in the chat: Gemini, Claude or any
  OpenAI-compatible model. The bot offers it once after `/start`; the user can skip it,
  and `/ai` adds a key at any time.
- Without a key the assistant stays out of the way: no hints, no disabled buttons.
- Keys are checked against the provider, the message with the key is deleted from the chat,
  and the key is stored encrypted.
- Sees open tasks, the running timer and the week's time, so it can answer
  `? what should I do first` with your actual data.
- Can create tasks: the model replies with `ADD: ...` lines that go through the same
  quick-add parser.

## Commands

| Command | What it does |
|---|---|
| any text | add a task |
| `? question` | ask the assistant |
| `/today`, `/inbox`, `/upcoming`, `/projects` | task lists |
| `/go title #project`, `/stop`, `/timer` | timer |
| `/log 45m title #project` | add time manually |
| `/report` | weekly report |
| `/ai` | connect a key, switch or remove models |
| `/forget` | clear the conversation with the assistant |

## Stack

- Python 3.11–3.15, asyncio
- [aiogram 3](https://docs.aiogram.dev/)
- SQLite via aiosqlite
- aiohttp for the LLM APIs, cryptography (Fernet) for stored keys
- pytest

## How it works

- **`parse.py`** turns free text into a task. Regexes use custom word boundaries so Cyrillic
  words with apostrophes (`п'ятниця`) are matched whole, and recurrence is parsed before plain
  weekdays so `кожного понеділка` is not read as "next Monday".
- **One running timer per user** is enforced by the database itself, with a partial unique
  index on `entries(user_id) WHERE stopped_at IS NULL`.
- **Reports** split an entry that crosses midnight between the two days.
- **API keys** are encrypted with Fernet before they reach SQLite. The encryption key comes from
  `SECRET_KEY` or is generated once into `data/secret.key`.
- **Reminders** run as a background task next to polling and check due tasks every 30 seconds.
  A reminder is marked as sent only after Telegram accepts it, so a dropped connection delays it
  instead of losing it.
- **AI providers** are called over plain HTTP with no SDKs, so adding one is a single function.
  A model that is overloaded, rate-limited or no longer exists hands over to the next one in the list.
- **Startup** waits for Telegram instead of crashing when the network is not up yet (autostart at logon),
  and a lock file next to the database stops a second copy of the bot from running.
- **Every message is checked against Telegram's HTML rules in the tests**: a fake Bot API session parses
  markup the way Telegram does, so a stray `<` fails a test instead of silencing the bot.

## Running locally

Python 3.11–3.15 is supported.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env, then set BOT_TOKEN
python -m nosi_tempo             # or: python main.py
```

### Windows autostart

`pythonw scripts\run_hidden.pyw` runs the bot without a console window and writes the log to
`data\bot.log`. If the Python that starts it has no dependencies installed, the script restarts itself
with `.venv\Scripts\pythonw.exe` from the project folder.

To start the bot at logon, create a task in Task Scheduler:

- Trigger: *At log on*.
- Action: *Start a program*, program `C:\path\to\nosi-tempo\.venv\Scripts\pythonw.exe`,
  arguments `scripts\run_hidden.pyw`, start in `C:\path\to\nosi-tempo`.
- Settings: untick *Stop the task if it runs longer than 3 days*, otherwise Windows stops the bot
  on the third day.

### Docker

```bash
docker build -t nosi-tempo .
docker run -d --env-file .env -v tempo:/data nosi-tempo
```

## If it doesn't work

Look at the console or at `data/bot.log` first: every startup problem is written there in plain words.

| In the log | What to do |
|---|---|
| `Не встановлено пакет ...` | install the dependencies into the Python that runs the bot: `python -m pip install -r requirements.txt`, or activate `.venv` first |
| `BOT_TOKEN порожній` | create `.env` next to `README.md` (not `.env.txt`) and paste the token from @BotFather |
| `Telegram не прийняв BOT_TOKEN` | the token was revoked or mistyped: get the current one in @BotFather, `/mybots` → API Token |
| `Telegram недоступний ... Наступна спроба` | no connection to api.telegram.org yet; the bot keeps retrying on its own |
| `Бот уже запущений` | another copy is running (often the autostart one): stop it in Task Manager first |
| `Conflict: terminated by other getUpdates request` | the same token runs somewhere else, e.g. on a server: keep only one copy |

## Tests

```bash
pip install pytest
python -m pytest
```

Covered: the quick-add and duration parsers, recurrence rules, task views, timers, reports,
encrypted key storage, the schema migration, settings, startup, and the bot's handlers end to end:
`tests/telegram_fake.py` runs the real dispatcher against a fake Bot API that rejects requests
the way Telegram does (broken HTML, oversized text, bad buttons, unanswered callbacks).

GitHub Actions runs the suite on Windows and Linux with Python 3.11–3.15 on every push, and also checks
that the real api.telegram.org rejection of a made-up token reaches the log in plain words, and that on
Windows `pythonw scripts\run_hidden.pyw` writes the reason for stopping to `data\bot.log`.

## Structure

```
main.py           shortcut: python main.py
nosi_tempo/
  __main__.py     entry point: logging, startup, polling and the reminder loop
  config.py       settings from .env and the environment
  bot.py          handlers, inline keyboards, reminders
  db.py           SQLite schema and queries
  parse.py        quick-add and duration parsing
  ai.py           Gemini, Claude and OpenAI-compatible clients
  fmt.py          message formatting
scripts/
  run_hidden.pyw  Windows: run without a console window
tests/
```

## Brand

The mark is a lowercase n drawn as a progress bar: the part behind the playhead is time already
spent, the part after it is what is left. Colours sit between Todoist's red and Toggl Track's orchid,
on a plum ink. All versions (light, dark, transparent, avatars) are in [`brand/`](brand), as SVG and PNG.
