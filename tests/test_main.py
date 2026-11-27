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


def test_other_process_holding_the_lock_blocks_start(tmp_path):
    import subprocess
    import sys
    import time

    from nosi_tempo.config import ROOT

    lock = tmp_path / "t.lock"
    code = (
        "import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[2]);"
        "from nosi_tempo.__main__ import SingleInstance;"
        "lock = SingleInstance(Path(sys.argv[1])); print(lock.acquire(), flush=True); time.sleep(60)"
    )
    proc = subprocess.Popen([sys.executable, "-c", code, str(lock), str(ROOT)], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "True"
        assert not entry.SingleInstance(lock).acquire()
    finally:
        proc.kill()
        proc.wait()
    # процес завершився — ОС знімає блокування (у Windows не миттєво)
    mine = entry.SingleInstance(lock)
    for _ in range(50):
        if mine.acquire():
            break
        time.sleep(0.1)
    assert mine.file is not None
    mine.release()


def test_ukrainian_log_survives_a_non_utf8_pipe(tmp_path):
    import subprocess
    import sys

    from nosi_tempo.config import ROOT

    # як у Windows із перенаправленням у файл: stderr у кодуванні cp1252
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); from nosi_tempo.__main__ import utf8_output, log, setup_logging;"
        "utf8_output(); setup_logging(''); log.error('памʼять → /mybots')"
    )
    env = {**__import__("os").environ, "PYTHONIOENCODING": "cp1252"}
    out = subprocess.run([sys.executable, "-c", code, str(ROOT)], capture_output=True, env=env, timeout=60)
    assert "памʼять → /mybots" in out.stderr.decode("utf-8")
    assert b"Logging error" not in out.stderr
