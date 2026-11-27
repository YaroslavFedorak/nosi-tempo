"""Фейковий Telegram для тестів: справжній Dispatcher з усіма хендлерами, але без мережі.

Сесія перевіряє запити так само суворо, як Telegram: HTML за правилами TDLib, довжину тексту,
callback_data до 64 байт і «message is not modified». Тож помилка розмітки в хендлері падає тут,
а не в людини в чаті.
"""
from __future__ import annotations

import itertools
import json
import re
import time
from typing import Any

from aiogram import Bot
from aiogram.client.default import Default, DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import TelegramMethod
from aiogram.types import CallbackQuery, Chat, InlineKeyboardMarkup, Message, MessageEntity, Update, User

TAGS = {"a", "b", "strong", "i", "em", "s", "strike", "del", "u", "ins", "tg-spoiler", "tg-emoji",
        "span", "pre", "code", "blockquote"}
ENTITIES = {"lt": "<", "gt": ">", "amp": "&", "quot": '"'}
BOT_USER = {"id": 123456, "is_bot": True, "first_name": "Nosi Tempo", "username": "nosi_tempo_test_bot"}
BOT_INFO = {
    **BOT_USER, "can_join_groups": True, "can_read_all_group_messages": False, "supports_inline_queries": False,
    "supports_guest_queries": False, "needs_inline_query_location": False, "can_connect_to_business": False,
    "has_main_web_app": False, "has_topics_enabled": False, "allows_users_to_create_topics": False,
    "has_topic_sidebar": False, "can_manage_bots": False, "supports_join_request_queries": False,
}


def parse_html(text: str) -> str:
    """Повертає текст без розмітки або кидає ValueError, як Telegram кидає «can't parse entities»."""
    out, stack, i = [], [], 0
    while i < len(text):
        c = text[i]
        if c == "&":
            m = re.match(r"&(#[0-9]+|#x[0-9a-fA-F]+|[a-zA-Z]+);?", text[i:])
            ch = None
            if m:
                ent = m.group(1)
                ch = chr(int(ent[2:], 16)) if ent.startswith("#x") else chr(int(ent[1:])) if ent.startswith("#") else ENTITIES.get(ent)
            if ch is not None:
                out.append(ch)
                i += m.end()
            else:
                out.append("&")
                i += 1
            continue
        if c != "<":
            out.append(c)
            i += 1
            continue
        end = text.find(">", i)
        if end == -1:
            raise ValueError(f"Unclosed tag at byte offset {i}")
        if text[i + 1 : i + 2] == "/":
            name = text[i + 2 : end].strip().lower()
            if not stack or stack[-1] != name:
                raise ValueError(f"Unexpected end tag {name!r} at byte offset {i}")
            stack.pop()
        else:
            name = re.split(r"[\s>]", text[i + 1 :], maxsplit=1)[0].lower()
            if name not in TAGS:
                raise ValueError(f'Unsupported start tag "{name}" at byte offset {i}')
            stack.append(name)
        i = end + 1
    if stack:
        raise ValueError(f"Can't find end tag corresponding to start tag {stack[-1]!r}")
    return "".join(out)


class FakeTelegram(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.messages: dict[tuple[int, int], dict] = {}
        self.order: list[tuple[int, int]] = []
        self.answered: dict[str, dict] = {}
        self.ids = itertools.count(1000)

    async def close(self) -> None:
        pass

    async def stream_content(self, *args: Any, **kwargs: Any):  # pragma: no cover
        yield b""

    def _fail(self, method: TelegramMethod, message: str):
        raise TelegramBadRequest(method=method, message=message)

    def _text(self, bot: Bot, method: TelegramMethod, text: str, parse_mode: Any) -> str:
        if isinstance(parse_mode, Default):
            parse_mode = bot.default[parse_mode.name]
        plain = text
        if parse_mode == ParseMode.HTML:
            try:
                plain = parse_html(text)
            except ValueError as exc:
                self._fail(method, f"Bad Request: can't parse entities: {exc}")
        if not plain.strip():
            self._fail(method, "Bad Request: message text is empty")
        if len(plain.encode("utf-16-le")) // 2 > 4096:
            self._fail(method, "Bad Request: message is too long")
        return plain

    def _markup(self, method: TelegramMethod, markup: Any) -> dict | None:
        if markup is None:
            return None
        if isinstance(markup, InlineKeyboardMarkup):
            for row in markup.inline_keyboard:
                for b in row:
                    if not b.text.strip() or not (1 <= len((b.callback_data or "x").encode()) <= 64):
                        self._fail(method, f"Bad Request: BUTTON_DATA_INVALID {b.callback_data!r}")
        return json.loads(markup.model_dump_json(exclude_none=True))

    def message(self, bot: Bot, key: tuple[int, int]) -> Message:
        st = self.messages[key]
        data = {"message_id": key[1], "date": st["date"], "chat": {"id": key[0], "type": "private"},
                "from": BOT_USER, "text": st["plain"]}
        if st["markup"] and "inline_keyboard" in st["markup"]:
            data["reply_markup"] = st["markup"]
        return Message.model_validate(data, context={"bot": bot})

    async def make_request(self, bot: Bot, method: TelegramMethod, timeout: int | None = None) -> Any:
        self.calls.append(method)
        name = type(method).__name__
        if name == "GetMe":
            return method.__returning__.model_validate(BOT_INFO, context={"bot": bot})
        if name == "SendMessage":
            plain = self._text(bot, method, method.text, method.parse_mode)
            key = (int(method.chat_id), next(self.ids))
            self.messages[key] = {"html": method.text, "plain": plain, "markup": self._markup(method, method.reply_markup),
                                  "date": int(time.time()), "bot": True}
            self.order.append(key)
            return self.message(bot, key)
        if name == "EditMessageText":
            key = (int(method.chat_id), int(method.message_id))
            st = self.messages.get(key)
            if st is None or not st["bot"]:
                self._fail(method, "Bad Request: message to edit not found")
            plain = self._text(bot, method, method.text, method.parse_mode)
            markup = self._markup(method, method.reply_markup)
            if st["html"] == method.text and st["markup"] == markup:
                self._fail(method, "Bad Request: message is not modified")
            st.update(html=method.text, plain=plain, markup=markup)
            return self.message(bot, key)
        if name == "AnswerCallbackQuery":
            if method.callback_query_id in self.answered:
                self._fail(method, "Bad Request: query is too old and response timeout expired or query ID is invalid")
            if method.text and len(method.text) > 200:
                self._fail(method, "Bad Request: MESSAGE_TOO_LONG")
            self.answered[method.callback_query_id] = {"text": method.text, "alert": method.show_alert}
            return True
        if name == "DeleteMessage":
            self.messages.setdefault((int(method.chat_id), int(method.message_id)), {})["deleted"] = True
            return True
        return True

    def sent(self, since: int = 0) -> list[str]:
        """Тексти (без розмітки) всіх надісланих і відредагованих повідомлень."""
        out = []
        for c in self.calls[since:]:
            if type(c).__name__ in ("SendMessage", "EditMessageText"):
                out.append(parse_html(c.text))
        return out


def make_bot(tg: FakeTelegram) -> Bot:
    return Bot("123456:TEST", session=tg, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


class Client:
    """Людина в особистому чаті з ботом."""

    def __init__(self, dp, bot: Bot, tg: FakeTelegram, uid: int, chat_type: str = "private"):
        self.dp, self.bot, self.tg, self.uid, self.chat_type = dp, bot, tg, uid, chat_type
        self.updates = itertools.count(1)

    def user(self) -> User:
        return User(id=self.uid, is_bot=False, first_name="Тест")

    async def send(self, text: str) -> list[str]:
        before = len(self.tg.calls)
        key = (self.uid, next(self.tg.ids))
        self.tg.messages[key] = {"html": text, "plain": text, "markup": None, "date": int(time.time()), "bot": False}
        entities = [MessageEntity(type="bot_command", offset=0, length=len(text.split()[0]))] if text.startswith("/") else None
        chat = Chat(id=self.uid if self.chat_type == "private" else -100, type=self.chat_type, first_name="Тест")
        msg = Message(message_id=key[1], date=int(time.time()), chat=chat, from_user=self.user(), text=text, entities=entities)
        await self.dp.feed_update(self.bot, Update(update_id=next(self.updates), message=msg))
        return self.tg.sent(before)

    def button(self, label: str, nth: int = 0) -> tuple[tuple[int, int], dict]:
        for key in reversed(self.tg.order):
            st = self.tg.messages[key]
            found = [b for row in (st.get("markup") or {}).get("inline_keyboard", []) for b in row
                     if b["text"] == label or (label.endswith("*") and b["text"].startswith(label[:-1]))]
            if key[0] == self.uid and not st.get("deleted") and len(found) > nth:
                return key, found[nth]
        raise AssertionError(f"немає кнопки {label!r}")

    async def press(self, label: str, nth: int = 0, data: str | None = None, inaccessible: bool = False) -> dict:
        key, b = self.button(label, nth) if data is None else (self.tg.order[-1], {"callback_data": data})
        before = len(self.tg.calls)
        qid = f"q{next(self.updates)}-{self.uid}"
        if inaccessible:
            message = {"chat": {"id": self.uid, "type": "private"}, "message_id": key[1], "date": 0}
        else:
            message = self.tg.message(self.bot, key).model_dump(mode="json", by_alias=True, exclude_none=True)
        cq = CallbackQuery.model_validate(
            {"id": qid, "from": self.user().model_dump(), "chat_instance": "ci", "data": b["callback_data"], "message": message},
            context={"bot": self.bot},
        )
        await self.dp.feed_update(self.bot, Update(update_id=next(self.updates), callback_query=cq))
        answer = self.tg.answered.get(qid)
        assert answer is not None, f"кнопка {label!r} лишилась без відповіді — у людини крутиться годинник"
        return {"answer": answer["text"], "alert": answer["alert"], "texts": self.tg.sent(before)}
