"""Split "tomorrow 9am call mom" into when to remind and what to say."""

import re
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import dateparser

MAX_AHEAD = timedelta(days=366)

_END = r"(?=\s|$)"

# Durations: 10m, 2h30m, 1h 30m, in 2 hours. Single letters must touch their number.
_PART = (
    r"\d{1,9}(?:[wdhms]|\s*(?:weeks?|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?))"
    r"(?![a-z])"
)
_DURATION = re.compile(rf"(?:in\s+)?({_PART}(?:\s*{_PART})*){_END}", re.IGNORECASE | re.ASCII)
_AMOUNT = re.compile(r"(\d+)\s*([a-z])", re.IGNORECASE | re.ASCII)
_SECONDS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}

# Dates and clock times. dateparser guesses freely ("a" is a date to it, and it
# ignores the 9 in "tomorrow at 9"), so it only ever sees text that matches these.
_WEEKDAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_DATE = (
    rf"(?:today|tonight|tomorrow|next\s+week|next\s+month|(?:next\s+)?{_WEEKDAY}"
    rf"|\d{{4}}-\d{{2}}-\d{{2}}"
    rf"|{_MONTH}\s+{_DAY}(?:,?\s+\d{{4}})?"
    rf"|{_DAY}\s+{_MONTH}(?:\s+\d{{4}})?){_END}"
)
_CLOCK = (
    r"(?:(?:1[0-2]|0?[1-9])(?::[0-5]\d)?\s*[ap]m|(?:[01]?\d|2[0-3]):[0-5]\d|noon|midnight)"
    + _END
)
_ABSOLUTE = re.compile(
    rf"(?:on\s+)?{_DATE}(?P<after>\s+(?:at\s+)?{_CLOCK})?"
    rf"|(?:at\s+)?(?P<clock>{_CLOCK})(?:\s+(?:on\s+)?{_DATE})?",
    re.IGNORECASE | re.ASCII,
)
# Left over after a date, these are a time we couldn't read, not the message.
_UNREAD_TIME = re.compile(r"at\s+\d|\d{1,2}(?::\d\d)?\s*[ap]\.m", re.IGNORECASE | re.ASCII)

_OFFSET = re.compile(r"(?:UTC|GMT)\s*([+-])(\d{1,2})(?::?([0-5]\d))?", re.IGNORECASE | re.ASCII)


class TimeError(ValueError):
    """No usable time. The message is meant for the user."""


def get_timezone(name: str) -> tzinfo:
    """An IANA name ("Asia/Manila") or a fixed offset ("UTC+8", "UTC+05:30")."""
    if match := _OFFSET.fullmatch(name.strip()):
        offset = timedelta(hours=int(match[2]), minutes=int(match[3] or 0))
        return timezone(-offset if match[1] == "-" else offset)
    try:
        return ZoneInfo(name.strip())
    except (KeyError, OSError) as e:
        raise ValueError(f"Unknown timezone '{name}'. Use e.g. Asia/Manila or UTC+8.") from e


def parse_reminder(text: str, now: datetime, tz: tzinfo) -> tuple[datetime, str]:
    """Return (due time in UTC, message). `now` must be timezone-aware.

    Clock times and dates are read in `tz`.
    """
    text = text.strip()
    now = now.astimezone(timezone.utc)

    if match := _DURATION.match(text):
        seconds = sum(int(n) * _SECONDS[u.lower()] for n, u in _AMOUNT.findall(match[1]))
        if seconds > MAX_AHEAD.total_seconds():
            raise TimeError("That's too far ahead (max 1 year).")
        due = now + timedelta(seconds=seconds)
        rest = text[match.end() :].strip()
    elif match := _ABSOLUTE.match(text):
        rest = text[match.end() :].strip()
        has_clock = match["after"] or match["clock"]
        if not has_clock and _UNREAD_TIME.match(rest):
            raise TimeError("Couldn't read that time. Write it like 9am, 9:30pm or 21:00.")
        due = _resolve(match[0], now, tz)
    else:
        raise TimeError("Start with a time, like 10m, 2h30m, tomorrow 9am or 2026-12-25 18:00.")

    if due <= now:
        raise TimeError("That time isn't in the future.")
    if due - now > MAX_AHEAD:
        raise TimeError("That's too far ahead (max 1 year).")
    return due, rest


def _resolve(phrase: str, now: datetime, tz: tzinfo) -> datetime:
    parsed = dateparser.parse(
        " ".join(phrase.split()),
        languages=["en"],
        settings={
            "PREFER_DATES_FROM": "future",
            # Naive wall-clock time in tz; the zone is attached to the result below.
            "RELATIVE_BASE": now.astimezone(tz).replace(tzinfo=None),
        },
    )
    if parsed is None:
        raise TimeError(f"Couldn't read the time '{phrase}'.")
    return parsed.replace(tzinfo=tz).astimezone(timezone.utc)
