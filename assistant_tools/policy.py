"""Programme rules for changing a session. Every rule an action must pass lives here.

The numbers come from the *current* FAQ entries. F017 (updated 2026-09-01) replaced F002,
so the notice period is 12 hours, not 24, and the limit is 3 reschedules a month, not 2.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, tzinfo

from .dataset import Session
from .errors import invalid
from .timeutil import format_instant

RESCHEDULE_NOTICE = timedelta(hours=12)  # FAQ F017
RESCHEDULES_PER_MONTH = 3  # FAQ F017; counted per student per calendar month (IST)
WINTER_BREAK = (date(2026, 12, 30), date(2027, 1, 3))  # FAQ F016, both days included
MAX_DAYS_AHEAD = 90  # assumption: a date further out is almost always a typo (wrong year)


def overlaps(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    """Half-open intervals: a session ending at 17:00 does not clash with one starting at 17:00."""
    return start_a < end_b and start_b < end_a


def overlaps_winter_break(start: datetime, end: datetime, tz: tzinfo) -> bool:
    first_day, last_day = WINTER_BREAK
    break_start = datetime.combine(first_day, time.min, tzinfo=tz)
    break_end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=tz)
    return overlaps(start, end, break_start, break_end)


def check_reschedule(
    session: Session,
    new_start: datetime,
    *,
    now: datetime,
    tz: tzinfo,
    sessions: Iterable[Session],
    reschedules_this_month: int,
) -> None:
    """Raise ``invalid_request`` with the reason if moving ``session`` to ``new_start``
    breaks a rule. The first rule that fails is reported, most fundamental first."""
    sid = session.session_id
    if session.status != "scheduled":
        raise invalid(f"Session {sid} is {session.status}; only scheduled sessions can be moved.")
    if session.start <= now:
        raise invalid(
            f"Session {sid} was due at {format_instant(session.start, tz)}, which has already "
            "passed, so it cannot be moved."
        )
    if session.start - now < RESCHEDULE_NOTICE:
        raise invalid(
            f"Session {sid} starts at {format_instant(session.start, tz)}, less than 12 hours "
            "from now. Sessions can only be moved with at least 12 hours' notice (FAQ F017). "
            "Suggest escalate_to_coach if the user cannot attend."
        )
    if reschedules_this_month >= RESCHEDULES_PER_MONTH:
        raise invalid(
            f"This student has already rescheduled {reschedules_this_month} sessions this "
            f"month; the limit is {RESCHEDULES_PER_MONTH} a month (FAQ F017)."
        )

    new_end = new_start + timedelta(minutes=session.duration_min)
    when = format_instant(new_start, tz)
    if new_start <= now:
        raise invalid(f"The new time {when} is in the past (now is {format_instant(now, tz)}).")
    if new_start - now < RESCHEDULE_NOTICE:
        raise invalid(
            f"The new time {when} is less than 12 hours from now; the new slot also needs at "
            "least 12 hours' notice (FAQ F017)."
        )
    if new_start - now > timedelta(days=MAX_DAYS_AHEAD):
        raise invalid(
            f"The new time {when} is more than {MAX_DAYS_AHEAD} days away. Check the date "
            "with the user."
        )
    if overlaps_winter_break(new_start, new_end, tz):
        raise invalid(
            f"The new time {when} falls in the winter break (30 December to 3 January), "
            "when no sessions run (FAQ F016)."
        )
    if new_start == session.start:
        raise invalid(f"Session {sid} is already at {when}; there is nothing to change.")

    for other in sessions:
        if other.session_id == sid or other.status != "scheduled":
            continue
        if not overlaps(new_start, new_end, other.start, other.end):
            continue
        if other.student_id == session.student_id:
            raise invalid(
                f"The new time {when} overlaps this student's session {other.session_id} at "
                f"{format_instant(other.start, tz)}."
            )
        if other.mentor_id == session.mentor_id:
            # Another family's session: say only that the mentor is busy, nothing about whom.
            raise invalid(
                f"{session.mentor_name} already has a session at {when}. Ask the user for "
                "another time."
            )
