from datetime import date

import pytest

from nosi_tempo.parse import next_due, parse_duration, parse_task, split_project

MON = date(2026, 11, 9)  # понеділок


def test_plain_title_stays_whole():
    p = parse_task("Купити хліб", MON)
    assert (p.title, p.due_date, p.project, p.priority) == ("Купити хліб", None, None, 4)


def test_tomorrow_time_project_priority():
    p = parse_task("Подзвонити мамі завтра о 18:00 #дім !1", MON)
    assert p.title == "Подзвонити мамі"
    assert p.due_date == date(2026, 11, 10)
    assert p.due_time == "18:00"
    assert p.project == "дім"
    assert p.priority == 1


def test_day_after_tomorrow_beats_tomorrow():
    assert parse_task("Зустріч післязавтра", MON).due_date == date(2026, 11, 11)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Звіт у пт", date(2026, 11, 13)),
        ("Звіт в п'ятницю", date(2026, 11, 13)),
        ("Звіт в пʼятницю", date(2026, 11, 13)),
        ("Планування пн", date(2026, 11, 16)),  # наступний понеділок, а не сьогодні
        ("Оплата 12.11", date(2026, 11, 12)),
        ("Оплата 1.03", date(2027, 3, 1)),
        ("Оплата 2026-12-01", date(2026, 12, 1)),
        ("Відпочити через 3 дні", date(2026, 11, 12)),
        ("Call mom tomorrow", date(2026, 11, 10)),
    ],
)
def test_dates(text, expected):
    assert parse_task(text, MON).due_date == expected


def test_words_inside_other_words_are_left_alone():
    p = parse_task("Прочитати Завтракова і пташку", MON)
    assert p.due_date is None
    assert p.title == "Прочитати Завтракова і пташку"


def test_time_alone_means_today():
    p = parse_task("Стендап о 10", MON)
    assert (p.title, p.due_date, p.due_time) == ("Стендап", MON, "10:00")


@pytest.mark.parametrize(
    "text, recur, due",
    [
        ("Спортзал щодня", "daily", MON),
        ("Ліки кожні 2 дні", "every:2", MON),
        ("Звіт щоп'ятниці #робота", "weekly", date(2026, 11, 13)),
        ("Ретро кожного понеділка", "weekly", MON),
        ("Рахунки щомісяця", "monthly", MON),
        ("Пошта по буднях", "weekdays", MON),
    ],
)
def test_recurrence(text, recur, due):
    p = parse_task(text, MON)
    assert p.recur == recur
    assert p.due_date == due


def test_next_due_skips_past_days():
    assert next_due(date(2026, 11, 5), "daily", MON) == date(2026, 11, 10)
    assert next_due(MON, "weekly", MON) == date(2026, 11, 16)
    assert next_due(date(2026, 1, 31), "monthly", date(2026, 1, 31)) == date(2026, 2, 28)
    assert next_due(date(2026, 11, 13), "weekdays", date(2026, 11, 13)) == date(2026, 11, 16)
    assert next_due(MON, "every:3", MON) == date(2026, 11, 12)


@pytest.mark.parametrize(
    "text, seconds, title",
    [
        ("45m рев'ю коду", 2700, "рев'ю коду"),
        ("1h30m дизайн", 5400, "дизайн"),
        ("1г 15хв дзвінок", 4500, "дзвінок"),
        ("1.5h читання", 5400, "читання"),
        ("1:30 зустріч", 5400, "зустріч"),
        ("зустріч 20хв", 1200, "зустріч"),
        ("просто текст", 0, "просто текст"),
    ],
)
def test_duration(text, seconds, title):
    assert parse_duration(text) == (seconds, title)


@pytest.mark.parametrize(
    "text, title, due, time",
    [
        ("Купити 1.5 кг цукру", "Купити 1.5 кг цукру", None, None),  # кількість, а не 1 травня
        ("Купити 3.10 кг", "Купити 3.10 кг", None, None),
        ("Знижка 3.10%", "Знижка 3.10%", None, None),
        ("Зустріч о 10.30", "Зустріч", MON, "10:30"),
        ("Звіт в 12.11", "Звіт", date(2026, 11, 12), None),
        ("Здати до 1.5.2026", "Здати", date(2026, 5, 1), None),
        ("Дзвінок у 15:00", "Дзвінок", MON, "15:00"),
        ("Зустріч в 12.11 о 15:00", "Зустріч", date(2026, 11, 12), "15:00"),
        ("Ретро кожного понеділка о 11", "Ретро", MON, "11:00"),
    ],
)
def test_numbers_dates_and_times_are_not_confused(text, title, due, time):
    p = parse_task(text, MON)
    assert (p.title, p.due_date, p.due_time) == (title, due, time)


@pytest.mark.parametrize(
    "text, seconds, title",
    [
        ("2 години дизайн", 7200, "дизайн"),
        ("30 хвилин читання", 1800, "читання"),
        ("1 година 15 хвилин дзвінок", 4500, "дзвінок"),
    ],
)
def test_duration_in_words(text, seconds, title):
    assert parse_duration(text) == (seconds, title)


def test_project_in_commands_matches_project_in_tasks():
    # раніше /go з «ʼ» створював окремий проєкт поруч із «'» із задач
    assert split_project("Біг #здоровʼя") == ("Біг", parse_task("Біг #здоровʼя", MON).project)
    assert split_project("без проєкту") == ("без проєкту", None)


def test_broken_recurrence_does_not_crash():
    assert next_due(MON, "every:abc", MON) == date(2026, 11, 10)


@pytest.mark.parametrize(
    "text, title, due, time",
    [
        ("Купити Sun Tzu", "Купити Sun Tzu", None, None),  # англійське скорочення без прийменника — не день
        ("Підготуватись до SAT", "Підготуватись до SAT", None, None),
        ("Call mom on fri", "Call mom", date(2026, 11, 13), None),
        ("Зустріч в 2 корпусі", "Зустріч в 2 корпусі", None, None),
        ("Зустріч в 9 завтра", "Зустріч", date(2026, 11, 10), "09:00"),
        ("Купити хліб завтра.", "Купити хліб.", date(2026, 11, 10), None),
        ("Зустріч о 7 вечора", "Зустріч", MON, "19:00"),
        ("Дзвінок в 3 дня", "Дзвінок", MON, "15:00"),
        ("Сон о 11 ночі", "Сон", MON, "23:00"),
        ("Call at 5pm", "Call", MON, "17:00"),
    ],
)
def test_everyday_phrases(text, title, due, time):
    p = parse_task(text, MON)
    assert (p.title, p.due_date, p.due_time) == (title, due, time)
