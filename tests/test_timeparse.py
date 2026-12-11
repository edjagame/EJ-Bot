from datetime import datetime, timedelta, timezone

import pytest

from ejbot.services.timeparse import TimeError, get_timezone, parse_reminder

MANILA = get_timezone("Asia/Manila")
# Friday 2026-12-11, 15:00 in Manila.
NOW = datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("text", "delta", "message"),
    [
        ("10m stretch", timedelta(minutes=10), "stretch"),
        ("2h30m check the oven", timedelta(hours=2, minutes=30), "check the oven"),
        ("1h 30m tea", timedelta(minutes=90), "tea"),
        ("1w2d3h4m5s x", timedelta(weeks=1, days=2, hours=3, minutes=4, seconds=5), "x"),
        ("in 2 hours call", timedelta(hours=2), "call"),
        ("10 MINUTES Tea", timedelta(minutes=10), "Tea"),
        ("5m 2 eggs", timedelta(minutes=5), "2 eggs"),
        ("5m line one\nline  two", timedelta(minutes=5), "line one\nline  two"),
        ("365d renew", timedelta(days=365), "renew"),
    ],
)
def test_durations(text, delta, message):
    assert parse_reminder(text, NOW, MANILA) == (NOW + delta, message)


@pytest.mark.parametrize(
    ("text", "local", "message"),
    [
        ("tomorrow 9am call mom", (2026, 12, 12, 9, 0), "call mom"),
        ("tomorrow at 9:30pm x", (2026, 12, 12, 21, 30), "x"),
        ("tomorrow 9am 2 eggs", (2026, 12, 12, 9, 0), "2 eggs"),
        ("9am tomorrow x", (2026, 12, 12, 9, 0), "x"),
        ("tomorrow stretch", (2026, 12, 12, 15, 0), "stretch"),
        ("2026-12-25 18:00 dinner", (2026, 12, 25, 18, 0), "dinner"),
        ("dec 25 6pm dinner", (2026, 12, 25, 18, 0), "dinner"),
        ("25th December at noon lunch", (2026, 12, 25, 12, 0), "lunch"),
        ("december 11th at 6pm x", (2026, 12, 11, 18, 0), "x"),
        ("next friday 9am x", (2026, 12, 18, 9, 0), "x"),
        ("on monday at 18:00 x", (2026, 12, 14, 18, 0), "x"),
        ("6pm a thing", (2026, 12, 11, 18, 0), "a thing"),
        ("at 9am x", (2026, 12, 12, 9, 0), "x"),  # already past 9am today
    ],
)
def test_dates_and_times_use_the_timezone(text, local, message):
    due, rest = parse_reminder(text, NOW, MANILA)
    assert due == datetime(*local, tzinfo=MANILA)
    assert due.utcoffset() == timedelta(0)
    assert rest == message


@pytest.mark.parametrize(
    "text",
    [
        "",
        "stretch",
        "5 call mom",
        "a thing",
        "may the force",
        "10mangoes",
        "0m now",
        "today 9am x",  # past
        "2025-01-01 x",
        "2026-02-30 x",
        "tomorrow at 9 call mom",
        "tomorrow 9 p.m. call mom",
        "367d x",
        "999999999w x",
        "2030-01-01 x",
    ],
)
def test_rejects(text):
    with pytest.raises(TimeError):
        parse_reminder(text, NOW, MANILA)


@pytest.mark.parametrize(
    ("name", "hours"),
    [("UTC", 0), ("UTC+8", 8), ("utc+08:00", 8), ("GMT-3", -3), ("UTC+5:30", 5.5), ("Asia/Manila", 8)],
)
def test_timezones(name, hours):
    assert NOW.astimezone(get_timezone(name)).utcoffset() == timedelta(hours=hours)


@pytest.mark.parametrize("name", ["", "Mars/Base", "UTC+99", "+8"])
def test_unknown_timezone(name):
    with pytest.raises(ValueError):
        get_timezone(name)
