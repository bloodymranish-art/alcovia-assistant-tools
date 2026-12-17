"""Reschedule rules at their exact boundaries, on made-up sessions."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from assistant_tools.dataset import Session
from assistant_tools.errors import ToolError
from assistant_tools.policy import check_reschedule, overlaps, overlaps_winter_break

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
SESSION = Session(
    session_id="X1",
    student_id="ST1",
    mentor_id="M1",
    mentor_name="Mentor One",
    type="mentor_1on1",
    start=datetime(2026, 12, 24, 17, 0, tzinfo=IST),
    duration_min=45,
    status="scheduled",
    summary=None,
)


def _check(
    session: Session, new_start: datetime, others: list[Session] | None = None, used: int = 0
) -> None:
    check_reschedule(
        session,
        new_start,
        now=NOW,
        tz=IST,
        sessions=[session, *(others or [])],
        reschedules_this_month=used,
    )


def _at(day: int, hour: int, minute: int = 0, month: int = 12, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=IST)


def test_touching_sessions_do_not_overlap() -> None:
    assert not overlaps(_at(24, 16), _at(24, 17), _at(24, 17), _at(24, 18))
    assert overlaps(_at(24, 16), _at(24, 17, 1), _at(24, 17), _at(24, 18))


@pytest.mark.parametrize(
    ("start", "inside"),
    [
        (_at(29, 23, 15), False),  # ends 30 Dec 00:00 exactly
        (_at(29, 23, 30), True),  # runs past midnight into the break
        (_at(3, 23, 0, month=1, year=2027), True),  # last day of the break
        (_at(4, 0, 0, month=1, year=2027), False),
    ],
)
def test_winter_break_edges(start: datetime, inside: bool) -> None:
    assert overlaps_winter_break(start, start + timedelta(minutes=45), IST) is inside


def test_session_exactly_12_hours_away_can_still_move() -> None:
    _check(replace(SESSION, start=NOW + timedelta(hours=12)), _at(28, 17))
    with pytest.raises(ToolError, match="less than 12 hours"):
        _check(replace(SESSION, start=NOW + timedelta(hours=11, minutes=59)), _at(28, 17))


def test_third_reschedule_is_allowed_fourth_is_not() -> None:
    _check(SESSION, _at(28, 17), used=2)
    with pytest.raises(ToolError, match="limit is 3"):
        _check(SESSION, _at(28, 17), used=3)


def test_back_to_back_with_own_session_is_fine_overlap_is_not() -> None:
    other = replace(SESSION, session_id="X2", start=_at(28, 18), mentor_id="M2")
    _check(SESSION, _at(28, 17, 15), [other])  # 17:15-18:00, then 18:00
    with pytest.raises(ToolError, match="overlaps this student's session X2"):
        _check(SESSION, _at(28, 17, 30), [other])


def test_cancelled_and_completed_sessions_do_not_block_a_slot() -> None:
    blockers = [
        replace(SESSION, session_id="X2", status="cancelled", start=_at(28, 17)),
        replace(SESSION, session_id="X3", status="completed", start=_at(28, 17)),
    ]
    _check(SESSION, _at(28, 17), blockers)


def test_mentor_clash_message_does_not_identify_the_other_family() -> None:
    other = replace(SESSION, session_id="X9", student_id="ST9", start=_at(28, 17))
    with pytest.raises(ToolError) as error:
        _check(SESSION, _at(28, 17, 30), [other])
    assert "Mentor One already has a session" in error.value.message
    assert "X9" not in error.value.message
    assert "ST9" not in error.value.message


def test_90_days_is_the_furthest_a_session_can_move() -> None:
    _check(SESSION, NOW + timedelta(days=90))
    with pytest.raises(ToolError, match="more than 90 days"):
        _check(SESSION, NOW + timedelta(days=90, minutes=1))
