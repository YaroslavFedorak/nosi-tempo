from nosi_tempo import fmt


def test_durations_are_safe_inside_telegram_html():
    # «<1 хв» Telegram читав як тег і відкидав повідомлення
    for seconds in (0, 1, 59, 60, 3599, 3600, 3661, 86_400):
        assert not set(fmt.duration(seconds)) & set("<>&")
    assert fmt.duration(30) == "менше хвилини"
    assert fmt.duration(5400) == "1 год 30 хв"


def test_html_escaping():
    assert fmt.h("<Купити> & «хліб» 'тут'") == "&lt;Купити&gt; &amp; «хліб» 'тут'"


def test_task_line_shortens_long_titles():
    line = fmt.task_line({"title": "x" * 300, "priority": 1}, __import__("datetime").date(2026, 11, 9), 1)
    assert line.startswith("1. !!! <b>") and len(line) < 140
