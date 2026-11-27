"""Хендлери бота від початку до кінця: справжній Dispatcher, база і фейковий Telegram."""
import asyncio
import itertools
from zoneinfo import ZoneInfo

from aiogram import Dispatcher
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.types import Chat, Location, Message, Update
from telegram_fake import Client, FakeTelegram, make_bot

from nosi_tempo import ai
from nosi_tempo import bot as chat
from nosi_tempo.config import Settings
from nosi_tempo.db import Store

TG = FakeTelegram()
BOT = make_bot(TG)
DP = Dispatcher()
chat.setup(DP)  # роутер можна підключити лише раз, тому диспетчер спільний, а база й користувач — свої
UIDS = itertools.count(1000)


def run(tmp_path, scenario):
    async def go():
        store = Store(tmp_path / "bot.db", ZoneInfo("Europe/Kyiv"))
        await store.open()
        DP["store"] = store
        DP["settings"] = Settings(
            bot_token="1:x", tz=store.tz, db_path=store.path, secret_key=b"",
            anthropic_model="m", openai_model="m", openai_base_url="http://127.0.0.1:9", gemini_model="m",
        )
        try:
            return await scenario(Client(DP, BOT, TG, next(UIDS)), store)
        finally:
            await store.close()

    return asyncio.run(go())


def test_timer_works_when_nothing_is_tracked_yet(tmp_path):
    # раніше «<1 хв» ламав HTML, і Telegram не надсилав жодного повідомлення таймера
    async def scenario(u, store):
        assert "Сьогодні разом: менше хвилини" in (await u.send("Таймер"))[0]
        assert (await u.send("/go Код #api"))[0].startswith("Код\n#api")
        assert (await u.send("/stop"))[0] == "Зупинено: Код, менше хвилини."

        await u.send("Подзвонити мамі #дім")
        started = await u.press("Старт таймера")
        assert started["answer"] == "Таймер пішов"
        assert started["texts"][0].startswith("Подзвонити мамі\n#дім")

        # друге натискання не ділить запис на два
        task = (await store.tasks(u.uid, "all"))[0]
        again = await u.press("", data=chat.TaskCb(action="go", id=task["id"]).pack())
        assert again["answer"] == "Таймер уже йде"
        entries = [e for e in await store.entries(u.uid, 0) if e["task_id"] == task["id"]]
        assert len(entries) == 1

        stopped = await u.press("Стоп")
        assert stopped["answer"] == "Записано менше хвилини"
        assert "або продовж одне з останніх" in stopped["texts"][0]
        await u.press("Подзвонити мамі  #дім")
        assert (await store.running(u.uid))["title"] == "Подзвонити мамі"

    run(tmp_path, scenario)


def test_report_with_less_than_a_minute(tmp_path):
    async def scenario(u, store):
        assert "Записано менше хвилини" in (await u.send("/log 0.01h коротко"))[0]
        await u.send("/log 45m рев'ю #api")
        report = (await u.send("/report"))[0]
        assert "Без проєкту" in report and "менше хвилини" in report and "api" in report

    run(tmp_path, scenario)


def test_menu_button_cancels_rename(tmp_path):
    async def scenario(u, store):
        await u.send("Стара назва")
        await u.press("Перейменувати")
        await u.send("Сьогодні")  # передумав і пішов у меню
        assert (await u.send("Купити хліб"))[0].startswith("Додано")
        assert {t["title"] for t in await store.tasks(u.uid, "all")} == {"Стара назва", "Купити хліб"}

        await u.press("Перейменувати")
        assert (await u.send("Нова назва"))[0].startswith("Перейменовано\n\nНова назва")

    run(tmp_path, scenario)


def test_link_is_never_taken_for_an_api_key(tmp_path):
    async def scenario(u, store):
        link = "https://example.com/very/long/path/to/article"
        await u.send("/ai")
        await u.press("Підключити ChatGPT")
        await u.send("Вхідні")
        before = len(u.tg.calls)
        assert (await u.send(link))[0].startswith("Додано")

        await u.send("/ai")
        await u.press("Підключити Gemini")
        assert (await u.send(link + "/2"))[0].startswith("Додано")  # навіть просто в режимі ключа

        assert not any(type(c).__name__ == "DeleteMessage" for c in u.tg.calls[before:])
        assert await store.ai_key_providers(u.uid) == []

    run(tmp_path, scenario)


def test_pasted_key_is_connected_and_never_becomes_a_task(tmp_path, monkeypatch):
    async def check(settings, provider, key):
        return "good" in key

    monkeypatch.setattr(ai, "check_key", check)

    async def scenario(u, store):
        before = len(u.tg.calls)
        key = "AIzaSyD-good-secret-1234567890abcdef"
        assert "підключено Gemini" in (await u.send(key))[-1]
        assert await store.ai_key(u.uid, "gemini") == key
        assert await store.tasks(u.uid, "all") == []

        # ключ Claude після «Підключити ChatGPT» усе одно потрапляє до Claude; поганий ключ можна надіслати ще раз
        await u.send("/ai")
        await u.press("Підключити ChatGPT")
        assert "Claude не прийняв" in (await u.send("sk-ant-bad-000000000000000000"))[-1]
        assert "підключено Claude" in (await u.send("sk-ant-good-00000000000000000"))[-1]

        deleted = [c for c in u.tg.calls[before:] if type(c).__name__ == "DeleteMessage"]
        assert len(deleted) == 3
        assert not any(key in t for t in u.tg.sent(before))

    run(tmp_path, scenario)


def test_project_card_returns_to_its_project(tmp_path):
    async def scenario(u, store):
        await u.send("Подзвонити мамі #дім")
        await u.send("Купити хліб #дім")
        await u.send("Проєкти")
        assert (await u.press("#дім*"))["texts"][0].startswith("#дім  2")
        await u.press("1.*")
        assert (await u.press("До списку"))["texts"][0].startswith("#дім  2")
        await u.press("1.*")
        deleted = await u.press("Видалити")
        assert deleted["answer"] == "Видалено"
        assert deleted["texts"][0].startswith("#дім  1")

    run(tmp_path, scenario)


def test_buttons_on_old_or_broken_messages_are_answered(tmp_path):
    async def scenario(u, store):
        await u.send("Задача сьогодні")
        moved = await u.press("Завтра", inaccessible=True)  # повідомлення вже недоступне для редагування
        assert "Коли: завтра" in moved["texts"][0]

        assert "не працює" in (await u.press("", data="old:button:format"))["answer"]
        gone = await u.press("", data=chat.TaskCb(action="open", id=999_999).pack())
        assert gone["alert"] and "немає" in gone["answer"]

    run(tmp_path, scenario)


def test_errors_are_reported_instead_of_silence(tmp_path, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("boom")

    async def scenario(u, store):
        await u.send("Задача")
        monkeypatch.setattr(store, "complete_task", boom)
        assert (await u.press("Готово"))["answer"] == chat.SORRY
        monkeypatch.setattr(store, "add_task", boom)
        assert await u.send("ще одна") == [chat.SORRY]

    run(tmp_path, scenario)


def test_long_assistant_reply_is_split_without_breaking_html(tmp_path, monkeypatch):
    reply = "\n".join(f"Рядок {i} з <тегом> & амперсандом, щоб відповідь була довгою." for i in range(200))

    async def ask(settings, store, uid, question):
        return {"reply": reply, "label": "Gemini", "provider": "gemini", "added": [{"title": "Задача <1>"}]}

    monkeypatch.setattr(ai, "ask", ask)

    async def scenario(u, store):
        await store.ensure_user(u.uid, "Тест")
        await store.set_ai_key(u.uid, "gemini", "AIza-test-key-0000000000000000")
        texts = await u.send("? розпиши план")
        assert texts[0] == "Думаю…" and len(texts) > 3 and chat.SORRY not in texts
        body = "\n".join(texts[1:])
        assert all(f"Рядок {i} з <тегом> & амперсандом" in body for i in range(200))
        assert texts[-1].endswith("Додано:\n— Задача <1>\n\nGemini")

    run(tmp_path, scenario)


def test_unknown_commands_and_group_chats(tmp_path):
    async def scenario(u, store):
        assert "Не знаю такої команди" in (await u.send("/foo"))[0]
        group = Client(DP, BOT, TG, u.uid, chat_type="group")
        assert await group.send("Купити хліб") == []  # у групах бот мовчить і нічого не записує
        assert await store.tasks(u.uid, "all") == []

    run(tmp_path, scenario)


class OfflineTelegram(FakeTelegram):
    def __init__(self, error):
        super().__init__()
        self.error = error

    async def make_request(self, bot, method, timeout=None):
        if type(method).__name__ == "SendMessage":
            raise self.error(method=method, message="test")
        return await super().make_request(bot, method, timeout)


def test_reminders_wait_for_network_and_skip_blocked_users(tmp_path):
    async def scenario(u, store):
        await u.send("Випити воду сьогодні о 00:00")
        await chat.send_reminders(make_bot(OfflineTelegram(TelegramNetworkError)), store)
        assert len(await store.due_reminders()) == 1  # мережі не було — нагадування не загубилось

        before = len(u.tg.calls)
        await chat.send_reminders(BOT, store)
        assert u.tg.sent(before) == ["Час: Випити воду"]
        assert await store.due_reminders() == []

        await u.send("Подзвонити сьогодні о 00:00")
        await chat.send_reminders(make_bot(OfflineTelegram(TelegramForbiddenError)), store)
        assert await store.due_reminders() == []  # заблокував бота — більше не пробуємо

    run(tmp_path, scenario)


def test_non_text_messages_get_a_hint(tmp_path):
    async def scenario(u, store):
        before = len(u.tg.calls)
        msg = Message(
            message_id=1, date=0, chat=Chat(id=u.uid, type="private"), from_user=u.user(),
            location=Location(latitude=50.45, longitude=30.52),
        )
        await DP.feed_update(BOT, Update(update_id=1, message=msg))
        assert u.tg.sent(before) == ["Я розумію лише текст: напиши задачу словами або відкрий /help."]

    run(tmp_path, scenario)


def test_tampered_buttons_cannot_reach_other_users_data(tmp_path):
    async def scenario(u, store):
        other = Client(DP, BOT, TG, next(UIDS))
        await other.send("Чужа таємниця #секрет")
        await other.send("/go Чужий таймер")
        await other.send("/stop")
        task = (await store.tasks(other.uid, "all"))[0]
        entry = (await store.recent_titles(other.uid, 1))[0]

        await u.send("/today")
        done = await u.press("", data=chat.TaskCb(action="done", id=task["id"]).pack())
        assert done["alert"] and (await store.task(other.uid, task["id"]))["done_at"] is None
        peek = await u.press("", data=chat.ListCb(view="project", pid=task["project_id"]).pack())
        assert not any("Чужа" in t or "секрет" in t for t in peek["texts"])
        again = await u.press("", data=chat.TimerCb(action="again", n=entry["id"]).pack())
        assert again["answer"] == "Цього запису вже немає"
        assert await store.running(u.uid) is None

    run(tmp_path, scenario)
