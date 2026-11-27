import asyncio
from types import SimpleNamespace

import pytest
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import GetMe

from nosi_tempo import __main__ as entry
from nosi_tempo.config import ConfigError


def test_second_instance_is_refused(tmp_path):
    first, second = entry.SingleInstance(tmp_path / "t.lock"), entry.SingleInstance(tmp_path / "t.lock")
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


class FlakyBot:
    def __init__(self, errors):
        self.errors = list(errors)

    async def delete_webhook(self, **kwargs):
        if self.errors:
            raise self.errors.pop(0)

    async def me(self):
        return SimpleNamespace(username="nosi_tempo_bot")


def test_startup_waits_for_network_and_rejects_bad_token(monkeypatch):
    pauses = []

    async def sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(entry.asyncio, "sleep", sleep)
    offline = TelegramNetworkError(method=GetMe(), message="ClientConnectorError")

    async def go():
        # при автозапуску мережі ще немає: бот чекає з наростаючою паузою, а не падає
        await entry.connect(FlakyBot([offline] * 5))
        assert pauses == [5, 10, 20, 40, 60]
        with pytest.raises(ConfigError, match="BOT_TOKEN"):
            await entry.connect(FlakyBot([TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")]))

    asyncio.run(go())


def test_logging_goes_to_file_without_console(tmp_path, monkeypatch):
    # під pythonw stderr немає: лог має опинитися у файлі, навіть якщо LOG_FILE не задано
    root = entry.logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    monkeypatch.setattr(entry.sys, "stderr", None)
    monkeypatch.setattr(entry, "ROOT", tmp_path)
    try:
        entry.setup_logging("")
        entry.log.error("перевірка")
        for handler in root.handlers:
            handler.flush()
        assert "перевірка" in (tmp_path / "data" / "bot.log").read_text(encoding="utf-8")
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
