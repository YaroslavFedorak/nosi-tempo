---
name: nosi-tempo
description: Local task manager and time tracker (a small Todoist + Toggl in one). Use when the user wants to add, list, complete, reschedule or delete tasks or to-dos, set recurring tasks, start/stop a work timer, log time spent, or see a weekly time report. Understands natural-language quick add in Ukrainian and English, e.g. "Подзвонити мамі завтра о 18:00 #дім !1" or "review PR tomorrow at 10 #work p2". Data stays on the user's machine in SQLite; no accounts or API keys.
---

# Nosi Tempo

Tasks and time tracking through one script: `scripts/tempo.py` (Python 3.9+, standard library only).
Run it with the skill's absolute path, for example:

```
python <skill-dir>/scripts/tempo.py list today
```

Data is stored in `~/.nosi-tempo/tempo.db`. Set `NOSI_TEMPO_DB` to use another file.
Put `--json` before the command when you need structured output to reason over
(`tempo.py --json list all`); show the user the plain-text version or your own summary.

Output is in English. When the user writes in Ukrainian, put `--lang uk` before the command
(`tempo.py --lang uk list today`), or set `NOSI_TEMPO_LANG=uk`. The quick-add parser understands
both languages either way.

## Quick-add syntax

Pass the user's words to `add` as they said them. The parser pulls out:

| Part | Examples |
|---|---|
| date | `сьогодні`, `завтра`, `післязавтра`, `пт`, `у понеділок`, `12.11`, `2026-12-24`, `через 3 дні`, `через тиждень`, `today`, `tomorrow`, `fri`, `in 3 days` |
| time | `о 18:00`, `о 9`, `14:30`, `at 10` |
| project | `#дім`, `#work` (created automatically; `_` becomes a space) |
| priority | `!1`…`!4` or `p1`…`p4` (1 is highest, default 4) |
| recurrence | `щодня`, `по буднях`, `щотижня`, `щомісяця`, `щоп'ятниці`, `кожного понеділка`, `кожні 2 дні`, `daily`, `weekdays`, `every monday`, `every 3 days` |

What is left becomes the title. If unsure how text will be read, run `parse "<text>"` first: it
shows the result and saves nothing.

## Commands

| Command | What it does |
|---|---|
| `add <text>` | add a task |
| `list [today\|upcoming\|inbox\|all\|done] [-p project] [--days N]` | `today` includes overdue; `upcoming` is the next 14 days; `done` is the last N days |
| `done <id> [<id>…]` | complete; a recurring task moves to its next date instead of closing |
| `reopen <id>` | undo completion |
| `edit <id> <text>` | change only what the text contains: date, time, `#project`, `!priority`, recurrence. Add `--rename` to also set the title from the remaining words, `--no-date` to clear the date, `--inbox` to drop the project |
| `delete <id>` | delete a task (ask the user first) |
| `start <title #project>` or `start --task <id>` | start a timer; a running timer is stopped first, so there is never more than one |
| `stop`, `status` | stop or show the running timer |
| `log <duration> <title #project> [--task id]` | add time manually: `45m`, `1h30m`, `1:30`, `2 год`, `30 хв` |
| `report [--days N]` | time by project, by day and by task (default 7 days; entries crossing midnight are split) |
| `projects` | projects with open task counts |
| `parse <text>` | dry run of the quick-add parser |

## How to work with the user

- Reply in the user's language. Use `--lang uk` for Ukrainian speakers; for any other language
  run it in English and translate or summarise the output.
- Task IDs are shown as `[12]`. When the user refers to a task by name, run `list all` (or
  `--json list all`) and pick the match; ask if two tasks fit.
- Confirm before `delete` and before completing several tasks at once.
- For "what should I do now?" read `--json list today`, `status` and `report`, then suggest an
  order: overdue and `!1` first, then by time, and mention the running timer if there is one.
- To plan a day or break a goal into steps, add each step with `add`, one call per task,
  keeping the user's project and dates.
- Never edit the database file directly; always go through the script.
