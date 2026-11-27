from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import suppress
from logging.handlers import RotatingFileHandler
from pathlib import Path

if __package__ in (None, ""):
    # запуск файлом напряму (python nosi_tempo/__main__.py або кнопка Run в IDE)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def utf8_output() -> None:
    # у файл чи pipe Windows пише в кодуванні системи (cp1251, cp1252), де немає «ʼ» чи «→»:
    # без цього українські повідомлення губилися б з UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, OSError, ValueError):
            pass


try:
    from aiogram import Bot, Dispatcher
    from aiogram.client.default import DefaultBotProperties
    from aiogram.enums import ParseMode
    from aiogram.exceptions import (
        TelegramNetworkError,
        TelegramNotFound,
        TelegramRetryAfter,
        TelegramServerError,
        TelegramUnauthorizedError,
    )

    from nosi_tempo import bot as chat
    from nosi_tempo.config import ROOT, ConfigError, load_env, load_settings, log_file
    from nosi_tempo.db import Store
except ImportError as exc:
    if (exc.name or "").startswith("nosi_tempo"):
        raise
    utf8_output()
    sys.exit(
        f"Не встановлено пакет {exc.name or exc}. Встанови залежності для цього Python:\n"
        f'    "{sys.executable}" -m pip install -r requirements.txt\n'
        "Якщо ставив їх у віртуальне середовище, спершу активуй його (.venv\\Scripts\\activate у Windows)."
    )

log = logging.getLogger("nosi_tempo")


def setup_logging(path: str) -> None:
    handlers: list[logging.Handler] = []
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    elif not path:
        # pythonw без консолі: без файлу лог просто зник би
        path = str(ROOT / "data" / "bot.log")
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers or [logging.NullHandler()],
        force=True,
    )


class SingleInstance:
    # другий процес з тією самою базою ділив би з першим оновлення Telegram: половина натискань
    # губилася б, перейменування й ключі ламалися б, а нагадування приходили б двічі

    def __init__(self, path: Path) -> None:
        self.path = path
        self.file = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self.file = f
        return True

    def release(self) -> None:
        if not self.file:
            return
        try:
            if os.name == "nt":
                import msvcrt

                # Windows знімає блокування при закритті файлу не одразу, тож знімаємо його явно
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            self.file.close()
            self.file = None


async def connect(bot: Bot) -> None:
    # при автозапуску мережа зʼявляється не одразу, тому чекаємо на Telegram, а не падаємо
    delay = 5
    while True:
        try:
            await bot.delete_webhook(drop_pending_updates=False)
            me = await bot.me()
            log.info("Підключено до Telegram: @%s", me.username)
            return
        except (TelegramUnauthorizedError, TelegramNotFound) as exc:
            raise ConfigError(
                "Telegram не прийняв BOT_TOKEN. Візьми актуальний токен у @BotFather (/mybots → API Token) "
                "і встав його в .env."
            ) from exc
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
        except (TelegramNetworkError, TelegramServerError, OSError, asyncio.TimeoutError) as exc:
            log.warning("Telegram недоступний (%s). Наступна спроба через %d с.", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


async def run() -> None:
    settings = load_settings()
    lock = SingleInstance(settings.db_path.with_name(settings.db_path.name + ".lock"))
    if not lock.acquire():
        raise ConfigError(
            f"Бот уже запущений (файл {lock.path} зайнятий іншим процесом). "
            "Зупини перший екземпляр — наприклад, у Диспетчері завдань — і запусти знову."
        )
    log.info("База: %s, часовий пояс: %s", settings.db_path, settings.tz.key)
    store = Store(settings.db_path, settings.tz, settings.secret_key)
    bot: Bot | None = None
    reminders: asyncio.Task | None = None
    try:
        await store.open()
        bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        dp = Dispatcher(settings=settings, store=store)
        chat.setup(dp)
        await connect(bot)
        await chat.set_commands(bot)
        reminders = asyncio.create_task(chat.reminders(bot, store))
        log.info("Бот працює. Зупинити: Ctrl+C")
        polling = asyncio.create_task(dp.start_polling(bot))
        try:
            await asyncio.shield(polling)
        except asyncio.CancelledError:
            # у Windows Ctrl+C скасовує задачу ззовні: зупиняємо polling штатно, без висячих запитів у лозі
            try:
                await asyncio.wait_for(dp.stop_polling(), 10)
            except Exception:
                polling.cancel()
            raise
    finally:
        if reminders:
            reminders.cancel()
            with suppress(asyncio.CancelledError):
                await reminders
        if bot:
            await bot.session.close()
        await store.close()
        lock.release()


def main() -> int:
    utf8_output()
    load_env()
    setup_logging(log_file())
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("Зупинено")
    except ConfigError as exc:
        log.error("%s", exc)
        return 2
    except Exception:
        log.exception("Бот зупинився через помилку")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
