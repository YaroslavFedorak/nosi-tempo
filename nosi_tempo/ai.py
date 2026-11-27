from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime

import aiohttp

from .config import Settings
from .db import Store, now
from .fmt import WEEKDAYS_SHORT, duration, task_meta
from .parse import parse_task

LABELS = {"gemini": "Gemini", "claude": "Claude", "openai": "ChatGPT"}
KEY_HELP = {
    "gemini": ("aistudio.google.com/apikey", "безкоштовний ліміт"),
    "claude": ("console.anthropic.com/settings/keys", "оплата за використання"),
    "openai": ("platform.openai.com/api-keys", "оплата за використання"),
}
MODEL_SETTING = {"gemini": "GEMINI_MODEL", "claude": "ANTHROPIC_MODEL", "openai": "OPENAI_MODEL"}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
CLAUDE_URL = "https://api.anthropic.com/v1"

# асистент додає задачі рядками «ADD: ...»; моделі інколи оформлюють їх як пункт списку чи жирним
RX_ADD = re.compile(r"^[ \t]*(?:[-*•][ \t]*)?\**[ \t]*ADD[ \t]*\**[ \t]*:[ \t]*\**[ \t]*(.+?)[ \t]*$", re.MULTILINE)
MAX_ADDED = 20

# API-ключ — це латиниця, цифри, «-», «_» і «.» без пробілів; посилання чи звичайна фраза сюди не підходять
RX_KEY = re.compile(r"[A-Za-z0-9_\-.]{20,300}")
KEY_PREFIXES = (("AIza", "gemini"), ("sk-ant-", "claude"), ("sk-", "openai"))


class AIError(Exception):
    pass


# модель перевантажена, вичерпано ліміт, її немає або вона не відповіла вчасно — пробуємо наступну
class Busy(Exception):
    def __init__(self, reason: str = "busy") -> None:
        super().__init__(reason)
        self.reason = reason


def looks_like_key(text: str) -> bool:
    return bool(RX_KEY.fullmatch(text.strip()))


def guess_provider(text: str) -> str | None:
    text = text.strip()
    if not looks_like_key(text):
        return None
    for prefix, provider in KEY_PREFIXES:
        if text.startswith(prefix):
            return provider
    return None


async def pick_provider(store: Store, user_id: int) -> str | None:
    available = await store.ai_key_providers(user_id)
    preferred = await store.ai_provider(user_id)
    if preferred in available:
        return preferred
    return available[0] if available else None


async def build_context(store: Store, user_id: int) -> str:
    today = store.today()
    tasks = await store.tasks(user_id, "all")
    running = await store.running(user_id)
    week = await store.report(user_id, 7)

    lines = [
        f"Зараз {datetime.now(store.tz):%Y-%m-%d %H:%M} ({store.tz.key}), {WEEKDAYS_SHORT[today.weekday()]}.",
        "",
        f"Відкриті задачі ({len(tasks)}):",
    ]
    for t in tasks[:80]:
        meta = task_meta(t, today)
        lines.append(f"- [p{t['priority']}] {t['title']}" + (f" ({meta})" if meta else ""))
    if not tasks:
        lines.append("- немає")
    lines.append("")
    if running:
        lines.append(f"Таймер іде: «{running['title']}», вже {duration(now() - running['started_at'])}.")
    else:
        lines.append("Таймер зараз не запущено.")
    lines.append(f"Час за 7 днів: {duration(week['total'])}.")
    for row in week["by_project"][:8]:
        lines.append(f"- {row['name']}: {duration(row['seconds'])}")
    return "\n".join(lines)


SYSTEM = """Ти — помічник у Telegram-боті Nosi Tempo: задачі та облік часу користувача.
Відповідай українською, коротко і по суті, без зайвих вступів. Форматування: звичайний текст,
можна короткі списки з дефісом. Не вигадуй задач чи цифр, яких немає в даних нижче.

Якщо користувач просить створити задачі (або план, який варто записати), додай у кінці
відповіді по одному рядку на задачу у форматі:
ADD: <назва> <дата/час словами> #<проєкт> !<1-4>
Наприклад: ADD: Підготувати звіт завтра о 10:00 #робота !2
Дата, проєкт і пріоритет необовʼязкові. Не пиши ADD-рядків, якщо про це не просили.

Дані користувача:
{context}
"""

ATTEMPT_TIMEOUT = aiohttp.ClientTimeout(total=25)
BUSY_STATUSES = {408, 409, 425}


def _error_message(data: object, status: int) -> str:
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])[:300]
    if isinstance(err, str) and err:
        return err[:300]
    return f"помилка {status}"


async def _post(session: aiohttp.ClientSession, label: str, url: str, headers: dict, body: dict) -> dict:
    try:
        async with session.post(url, headers=headers, json=body, timeout=ATTEMPT_TIMEOUT) as r:
            status, raw = r.status, await r.text()
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise Busy("busy") from exc
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}  # проксі чи балансувальник інколи віддають HTML замість JSON
    if status == 429:
        raise Busy("limit")
    if status == 404:
        raise Busy("missing")  # модель перейменували або вимкнули — є сенс спробувати наступну
    if status >= 500 or status in BUSY_STATUSES:
        raise Busy("busy")
    if status in (401, 403):
        raise AIError(f"{label} відхилив ключ: {_error_message(data, status)}. Додай новий через /ai.")
    if status >= 400:
        raise AIError(f"{label}: {_error_message(data, status)}")
    if not isinstance(data, dict):
        raise Busy("busy")
    return data


async def _claude(s: Settings, model: str, key: str, session, system: str, msgs: list[dict]) -> str:
    data = await _post(
        session,
        "Claude",
        f"{CLAUDE_URL}/messages",
        {"x-api-key": key, "anthropic-version": "2023-06-01"},
        {"model": model, "max_tokens": 1500, "system": system, "messages": msgs},
    )
    return "".join(b.get("text", "") for b in data.get("content") or [] if b.get("type") == "text")


async def _openai(s: Settings, model: str, key: str, session, system: str, msgs: list[dict]) -> str:
    data = await _post(
        session,
        "ChatGPT",
        f"{s.openai_base_url}/chat/completions",
        {"Authorization": f"Bearer {key}"},
        {"model": model, "messages": [{"role": "system", "content": system}, *msgs]},
    )
    choices = data.get("choices") or []
    if not choices:
        raise Busy("empty")
    content = (choices[0].get("message") or {}).get("content") or ""
    if isinstance(content, list):  # деякі OpenAI-сумісні API віддають список частин
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content


async def _gemini(s: Settings, model: str, key: str, session, system: str, msgs: list[dict]) -> str:
    contents = [
        {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
        for m in msgs
    ]
    data = await _post(
        session,
        "Gemini",
        f"{GEMINI_URL}/models/{model}:generateContent",
        {"x-goog-api-key": key},
        {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents},
    )
    candidates = data.get("candidates") or []
    if not candidates:
        raise Busy("empty")  # запит відфільтровано або модель нічого не повернула
    parts = (candidates[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


CALLS = {"claude": _claude, "openai": _openai, "gemini": _gemini}


def models_for(s: Settings, provider: str) -> list[str]:
    raw = {"claude": s.anthropic_model, "openai": s.openai_model, "gemini": s.gemini_model}[provider]
    return [m.strip() for m in raw.split(",") if m.strip()]


def _check_request(s: Settings, provider: str, key: str) -> tuple[str, dict]:
    if provider == "gemini":
        return f"{GEMINI_URL}/models?pageSize=1", {"x-goog-api-key": key}
    if provider == "claude":
        return f"{CLAUDE_URL}/models?limit=1", {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return f"{s.openai_base_url}/models", {"Authorization": f"Bearer {key}"}


# True — ключ робочий, False — провайдер його відхилив, None — перевірити не вдалося (мережа, ліміти)
async def check_key(s: Settings, provider: str, key: str) -> bool | None:
    url, headers = _check_request(s, provider, key)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.get(url, headers=headers) as r:
                if r.status in (400, 401, 403):
                    return False
                return r.status < 300 or None
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return None


def _failure(name: str, models: list[str], reasons: list[str]) -> str:
    label = LABELS[name]
    if reasons and all(r == "limit" for r in reasons):
        return f"У {label} вичерпано ліміт запитів для твого ключа. Спробуй пізніше або підключи іншу модель у /ai."
    if reasons and all(r == "missing" for r in reasons):
        return (
            f"{label} не знає жодної з моделей: {', '.join(models)}. "
            f"Власник бота має оновити {MODEL_SETTING[name]} у .env."
        )
    if reasons and all(r == "empty" for r in reasons):
        return f"{label} повернув порожню відповідь. Спробуй сформулювати інакше."
    return f"{label} зараз перевантажений і не відповідає. Спробуй за кілька хвилин."


async def ask(settings: Settings, store: Store, user_id: int, message: str) -> dict:
    name = await pick_provider(store, user_id)
    if not name:
        raise AIError("Асистент не підключений. Додай свій ключ командою /ai.")
    key = await store.ai_key(user_id, name)
    if not key:
        # запис є, але не розшифровується: змінився SECRET_KEY або data/secret.key
        await store.delete_ai_key(user_id, name)
        raise AIError(
            f"Не вдалося прочитати збережений ключ {LABELS[name]}: схоже, змінився ключ шифрування бота. "
            "Додай його ще раз через /ai."
        )
    models = models_for(settings, name)
    if not models:
        raise AIError(f"Для {LABELS[name]} не задано жодної моделі: перевір {MODEL_SETTING[name]} у .env.")

    history = await store.ai_history(user_id, 12)
    msgs = [{"role": h["role"], "content": h["content"]} for h in history]
    msgs.append({"role": "user", "content": message})
    system = SYSTEM.format(context=await build_context(store, user_id))

    reply, reasons = None, []
    async with aiohttp.ClientSession() as session:
        # моделі з налаштувань пробуємо по черзі, поки одна не відповість
        for model in models:
            try:
                text = (await CALLS[name](settings, model, key, session, system, msgs)).strip()
            except Busy as exc:
                reasons.append(exc.reason)
                continue
            if text:
                reply = text
                break
            reasons.append("empty")
    if reply is None:
        raise AIError(_failure(name, models, reasons))

    added = []
    for line in RX_ADD.findall(reply)[:MAX_ADDED]:
        line = line.strip("* ")
        if line:
            added.append(await store.add_task(user_id, parse_task(line, store.today())))
    visible = RX_ADD.sub("", reply).strip() or "Готово."

    await store.ai_remember(user_id, "user", message)
    await store.ai_remember(user_id, "assistant", reply)
    return {"provider": name, "label": LABELS[name], "reply": visible, "added": added}
