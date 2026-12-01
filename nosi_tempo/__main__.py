from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from . import bot as chat
from . import todoist
from .config import load_settings
from .db import Store

log = logging.getLogger("nosi_tempo")


async def wait_for_telegram(bot: Bot) -> None:
    # після ввімкнення ПК мережа з'являється не одразу — чекаємо, а не падаємо
    delay = 5
    while True:
        try:
            me = await bot.get_me()
            log.info("Telegram доступний: @%s", me.username)
            return
        except Exception as e:
            log.warning("Telegram недоступний (%s), повтор через %s с", e, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


async def main() -> None:
    settings = load_settings()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        filename=settings.log_file or None,
        encoding="utf-8",
    )
    log.info("Запуск бота")

    store = Store(settings.db_path, settings.tz, settings.secret_key)
    await store.open()
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    background: list[asyncio.Task] = []

    # усе після store.open() — всередині try: інакше при помилці потік aiosqlite
    # не закривається і процес висить «живим», але нічого не робить
    try:
        await wait_for_telegram(bot)
        dp = Dispatcher(settings=settings, store=store)
        await chat.setup(bot, dp, store)
        background.append(asyncio.create_task(chat.reminders(bot, store)))
        background.append(asyncio.create_task(todoist.loop(store)))
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot)
    finally:
        for task in background:
            task.cancel()
        await store.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except BaseException:
        # під pythonw немає консолі, тож без цього причина падіння губиться
        logging.getLogger("nosi_tempo").exception("Бот впав")
        raise
