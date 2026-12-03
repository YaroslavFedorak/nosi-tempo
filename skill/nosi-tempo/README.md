# Nosi Tempo skill

Task manager and time tracker for AI coding agents (Claude Code, Codex, Cursor and others that
read `SKILL.md`). Talk to your agent the way you'd write a sticky note:

> Подзвонити мамі завтра о 18:00 #дім !1
> review PR tomorrow at 10 #work p2
> start a timer on the report · how much did I work this week?

- Natural-language quick add in English and Ukrainian: dates, times, `#projects`, `!priorities`.
- Answers in English or Ukrainian (`--lang uk`).
- Recurring tasks (`щодня`, `по буднях`, `every monday`, `every 3 days`): completing one moves
  it to the next date.
- One-click timer, manual time logs (`45m`, `1:30`, `2 год`), weekly report by project, day and task.
- Local and private: one SQLite file in `~/.nosi-tempo/`, Python standard library only,
  no accounts, no API keys, no network.

## Install

Copy the `nosi-tempo` folder into your agent's skills directory, for example
`~/.claude/skills/nosi-tempo` for Claude Code. Needs Python 3.9+.

Based on the [Nosi Tempo](https://github.com/YaroslavFedorak/nosi-tempo) Telegram bot.
