import asyncio
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nosi_tempo import fmt, i18n
from nosi_tempo.db import Store

TODAY = date(2026, 11, 9)


@pytest.fixture(autouse=True)
def reset_lang():
    yield
    i18n.use(i18n.DEFAULT)


def test_both_languages_have_the_same_keys():
    assert set(i18n.TEXTS["uk"]) == set(i18n.TEXTS["en"])


@pytest.mark.parametrize(
    "lang, expected",
    [("uk", ("1 год 5 хв", "завтра", "щодня", "кожні 3 дн.")), ("en", ("1 h 5 min", "tomorrow", "daily", "every 3 days"))],
)
def test_formatting_follows_language(lang, expected):
    i18n.use(lang)
    got = (fmt.duration(3900), fmt.day(date(2026, 11, 10), TODAY), i18n.recur_label("daily"), i18n.recur_label("every:3"))
    assert got == expected


def test_overdue_and_weekday_in_english():
    i18n.use("en")
    task = {"due_date": "2026-11-02", "due_time": None, "project": "work", "recur": None, "tracked": 0}
    assert fmt.task_meta(task, TODAY) == "overdue: Mon, 2 Nov, #work"


def test_menu_buttons_match_in_any_language():
    assert i18n.both("btn_today") == {"Сьогодні", "Today"}


def test_telegram_language_code():
    assert [i18n.from_telegram(c) for c in ("uk", "uk-UA", "en", "de", None)] == ["uk", "uk", "en", "en", "en"]


def test_user_language_is_stored_and_kept():
    async def run():
        s = Store(Path(":memory:"), ZoneInfo("Europe/Kyiv"))
        await s.open()
        try:
            assert await s.ensure_user(1, "a", "en") == "en"
            assert await s.ensure_user(1, "a", "uk") == "en"  # мова з Telegram не перебиває збережену
            await s.set_lang(1, "uk")
            assert await s.lang(1) == "uk"
        finally:
            await s.close()

    asyncio.run(run())
