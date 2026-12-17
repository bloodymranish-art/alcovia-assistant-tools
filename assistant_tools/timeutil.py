"""Parsing and formatting of dates and times.

Every instant is timezone-aware, so a session stored as ``06:00Z`` and "now" at
``10:00+05:30`` compare correctly. Responses always use the programme's offset
(IST, +05:30): a family should never be told 06:00 for an 11:30 session.
"""

from __future__ import annotations

import re
from datetime import date, datetime, tzinfo

from .errors import clarify, invalid

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DAY_MONTH_YEAR = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")


def parse_instant(text: str, default_tz: tzinfo) -> datetime:
    """Parse an ISO 8601 timestamp. One without a UTC offset is read in ``default_tz``.

    Raises ``ValueError`` for anything that is not ISO 8601.
    """
    value = datetime.fromisoformat(text)
    return value if value.tzinfo is not None else value.replace(tzinfo=default_tz)


def format_instant(value: datetime, tz: tzinfo) -> str:
    """Render an instant in the programme's timezone, e.g. ``2026-12-22T18:00:00+05:30``."""
    return value.astimezone(tz).isoformat(timespec="seconds")


def parse_record_date(text: str) -> tuple[date, bool]:
    """Parse a date found in the dataset. Returns the date and whether it had to be reformatted.

    The data mixes ``YYYY-MM-DD`` with ``DD/MM/YYYY``. Slash dates are read day-first:
    ``17/12/2026`` can only be day-first, the data is Indian, and day-first puts every
    slash date in the same Oct-Dec window as the ISO dates around it.
    Raises ``ValueError`` for any other shape.
    """
    if _ISO_DATE.fullmatch(text):
        return date.fromisoformat(text), False
    match = _DAY_MONTH_YEAR.fullmatch(text)
    if match is None:
        raise ValueError(f"unrecognised date {text!r}")
    day, month, year = (int(part) for part in match.groups())
    return date(year, month, day), True


def parse_date_arg(name: str, text: str) -> date:
    """Parse a ``YYYY-MM-DD`` tool argument, or refuse with a message the model can act on."""
    try:
        if not _ISO_DATE.fullmatch(text):
            raise ValueError(text)
        return date.fromisoformat(text)
    except ValueError:
        raise invalid(
            f"'{name}' must be a date in YYYY-MM-DD format, e.g. 2026-11-01; got {text!r}."
        ) from None


def parse_datetime_arg(name: str, text: str, default_tz: tzinfo) -> datetime:
    """Parse an ISO 8601 date-time tool argument.

    A bare date is ambiguous (which time of day?), so it asks for clarification rather
    than guessing midnight. A time without a UTC offset is read in ``default_tz`` (IST).
    """
    if _ISO_DATE.fullmatch(text):
        raise clarify(
            f"'{name}' has a date ({text}) but no time of day. Ask the user what time they "
            f"want, then send it as e.g. {text}T17:30:00+05:30."
        )
    try:
        return parse_instant(text, default_tz)
    except ValueError:
        raise invalid(
            f"'{name}' must be an ISO 8601 date and time, e.g. 2026-12-28T17:30:00+05:30; "
            f"got {text!r}."
        ) from None
