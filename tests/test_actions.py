"""The three action tools. Each success changes state and adds exactly one log line;
each refusal changes nothing and logs nothing.

Reschedule rules come from the current FAQ: 12 hours' notice and 3 reschedules per
student per month (F017, which replaced F002), no sessions 30 Dec - 3 Jan (F016).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.conftest import Call, error_code, log_lines, ok


def _reschedule(
    call: Call, session_id: str, new: str, caller: tuple[str, str] = ("C01", "coach")
) -> Any:
    return call("reschedule_session", *caller, session_id=session_id, new_datetime=new)


def _start_of(call: Call, caller: tuple[str, str], student_id: str, session_id: str) -> str:
    sessions = ok(call("list_sessions", *caller, student_id=student_id))["sessions"]
    return str(next(s["start"] for s in sessions if s["session_id"] == session_id))


# -- reschedule_session: the happy path -------------------------------------------


def test_reschedule_is_visible_to_later_calls_and_logged(call: Call, log_path: Path) -> None:
    moved = ok(_reschedule(call, "S001", "2026-12-23T17:00:00+05:30", ("P001", "parent")))
    assert moved["session"]["start"] == "2026-12-23T17:00:00+05:30"
    assert _start_of(call, ("ST001", "teen"), "ST001", "S001") == "2026-12-23T17:00:00+05:30"

    [entry] = log_lines(log_path)
    assert entry["tool"] == "reschedule_session"
    assert (entry["caller_id"], entry["role"], entry["student_id"]) == ("P001", "parent", "ST001")
    assert entry["previous_start"] == "2026-12-22T18:00:00+05:30"
    assert entry["result"] == moved


def test_upcoming_order_follows_the_new_time(call: Call) -> None:
    """S005 moves from 29 Dec to 28 Dec... and S067 (26 Dec) stays first."""
    ok(_reschedule(call, "S005", "2026-12-28T17:30:00+05:30", ("P014", "parent")))
    upcoming = ok(call("list_sessions", "P014", "parent", status="upcoming"))["sessions"]
    assert [(s["session_id"], s["start"]) for s in upcoming] == [
        ("S067", "2026-12-26T18:00:00+05:30"),
        ("S005", "2026-12-28T17:30:00+05:30"),
    ]


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ("2026-12-23T11:30:00Z", "2026-12-23T17:00:00+05:30"),  # UTC is converted to IST
        ("2026-12-23T17:00:00", "2026-12-23T17:00:00+05:30"),  # no offset: read as IST
        ("2026-12-23 17:00", "2026-12-23T17:00:00+05:30"),
    ],
)
def test_new_time_in_any_offset_is_stored_and_shown_in_ist(
    call: Call, given: str, stored: str
) -> None:
    assert ok(_reschedule(call, "S001", given))["session"]["start"] == stored


def test_teens_parents_and_coaches_can_all_reschedule_their_own(call: Call) -> None:
    ok(_reschedule(call, "S001", "2026-12-23T17:00:00+05:30", ("ST001", "teen")))
    ok(_reschedule(call, "S002", "2026-12-24T18:00:00+05:30", ("P004", "parent")))
    ok(_reschedule(call, "S003", "2026-12-28T18:00:00+05:30", ("C02", "coach")))


def test_moving_a_session_out_of_the_winter_break_clears_its_warning(call: Call) -> None:
    moved = ok(_reschedule(call, "S068", "2027-01-05T18:30:00+05:30", ("P015", "parent")))
    assert "warnings" not in moved["session"]


def test_freed_slot_can_be_taken_by_another_session(call: Call) -> None:
    """Changes are visible to the clash check too: S004 leaves 24 Dec 17:00, S003 takes it."""
    ok(_reschedule(call, "S004", "2026-12-28T17:00:00+05:30", ("P004", "parent")))
    ok(_reschedule(call, "S003", "2026-12-24T17:00:00+05:30", ("P004", "parent")))


# -- reschedule_session: refusals ---------------------------------------------------


@pytest.mark.parametrize(
    ("session_id", "new", "reason"),
    [
        ("S009", "2026-12-28T17:00:00+05:30", "is cancelled"),  # ST004's cancelled session
        ("S013", "2026-12-28T17:00:00+05:30", "is completed"),
        ("S006", "2026-12-28T17:00:00+05:30", "already passed"),  # stale "scheduled", 15 Dec
        ("S007", "2026-12-28T17:00:00+05:30", "less than 12 hours"),  # 11:30 IST today, UTC in data
    ],
)
def test_session_that_cannot_move_is_refused(
    call: Call, session_id: str, new: str, reason: str
) -> None:
    coach = {"S009": "C03", "S013": "C01", "S006": "C01", "S007": "C03"}[session_id]
    response = _reschedule(call, session_id, new, (coach, "coach"))
    assert error_code(response) == "invalid_request"
    assert reason in response["error"]["message"]


@pytest.mark.parametrize(
    ("new", "reason"),
    [
        ("2026-12-20T17:00:00+05:30", "in the past"),
        ("2026-12-21T21:59:00+05:30", "less than 12 hours from now"),
        ("2027-03-22T17:00:00+05:30", "more than 90 days"),
        ("2026-12-30T17:00:00+05:30", "winter break"),
        ("2027-01-03T18:00:00+05:30", "winter break"),
        ("2026-12-29T23:30:00+05:30", "winter break"),  # 23:30-00:15 runs into 30 Dec
        ("2026-12-22T18:00:00+05:30", "already at"),  # S001's current time
        ("2026-12-26T16:00:00+05:30", "Karan Oberoi already has a session"),  # S002, another family
    ],
)
def test_new_time_that_breaks_a_rule_is_refused(call: Call, new: str, reason: str) -> None:
    response = _reschedule(call, "S001", new)
    assert error_code(response) == "invalid_request"
    assert reason in response["error"]["message"]


def test_boundaries_exactly_12_hours_ahead_and_right_after_the_break_are_allowed(
    call: Call,
) -> None:
    ok(_reschedule(call, "S001", "2026-12-21T22:00:00+05:30"))
    ok(_reschedule(call, "S002", "2027-01-04T00:00:00+05:30"))


def test_clash_with_the_students_own_session_names_that_session(call: Call) -> None:
    """S003 and S004 both belong to ST006: moving S003 onto S004's slot is refused."""
    response = _reschedule(call, "S003", "2026-12-24T17:30:00+05:30", ("P004", "parent"))
    assert error_code(response) == "invalid_request"
    assert "S004" in response["error"]["message"]


def test_clash_with_another_familys_session_reveals_nothing_about_it(call: Call) -> None:
    response = _reschedule(call, "S001", "2026-12-26T16:30:00+05:30", ("P001", "parent"))
    message = response["error"]["message"]
    assert error_code(response) == "invalid_request"
    for leak in ("S002", "ST005", "Kabir", "Sethi"):
        assert leak not in message


def test_fourth_reschedule_in_a_month_is_refused(call: Call, log_path: Path) -> None:
    """F017: up to 3 reschedules per student per month. Each successful move counts."""
    for new in (
        "2026-12-23T17:00:00+05:30",
        "2026-12-24T17:00:00+05:30",
        "2026-12-28T17:00:00+05:30",
    ):
        ok(_reschedule(call, "S001", new, ("P001", "parent")))
    response = _reschedule(call, "S016", "2027-01-12T17:30:00+05:30", ("P001", "parent"))
    assert error_code(response) == "invalid_request"
    assert "limit is 3" in response["error"]["message"]
    assert len(log_lines(log_path)) == 3


def test_limit_is_per_student_and_refusals_do_not_count(call: Call) -> None:
    for _ in range(3):
        assert (
            error_code(_reschedule(call, "S001", "2026-12-30T17:00:00+05:30")) == "invalid_request"
        )
    for new in (
        "2026-12-23T17:00:00+05:30",
        "2026-12-24T17:00:00+05:30",
        "2026-12-28T17:00:00+05:30",
    ):
        ok(_reschedule(call, "S001", new))  # ST001: three moves still allowed after refusals
    ok(_reschedule(call, "S002", "2026-12-28T16:00:00+05:30"))  # ST005 has its own allowance


def test_date_without_a_time_asks_for_clarification(call: Call) -> None:
    response = _reschedule(call, "S001", "2026-12-28")
    assert error_code(response) == "needs_clarification"
    assert "time of day" in response["error"]["message"]


@pytest.mark.parametrize(
    "bad", ["next Thursday 5pm", "28/12/2026 17:30", "2026-13-01T10:00:00+05:30"]
)
def test_unreadable_new_time_is_invalid(call: Call, bad: str) -> None:
    assert error_code(_reschedule(call, "S001", bad)) == "invalid_request"


def test_unknown_and_other_familys_sessions(call: Call) -> None:
    assert error_code(_reschedule(call, "S999", "2026-12-28T17:00:00+05:30")) == "not_found"
    other = _reschedule(call, "S002", "2026-12-28T17:00:00+05:30", ("P001", "parent"))
    assert error_code(other) == "forbidden"


def test_refusals_change_nothing_and_log_nothing(call: Call, log_path: Path) -> None:
    attempts = [
        ("S001", "2026-12-30T17:00:00+05:30", ("P001", "parent")),  # winter break
        ("S002", "2026-12-28T17:00:00+05:30", ("P001", "parent")),  # not their session
        ("S007", "2026-12-28T17:00:00+05:30", ("P008", "parent")),  # too little notice
    ]
    for session_id, new, caller in attempts:
        assert not _reschedule(call, session_id, new, caller)["ok"]
    assert _start_of(call, ("C01", "coach"), "ST001", "S001") == "2026-12-22T18:00:00+05:30"
    assert log_lines(log_path) == []


# -- escalate_to_coach and log_feedback -------------------------------------------------


def test_escalation_goes_to_the_students_own_coach(call: Call, log_path: Path) -> None:
    """P004's children have different coaches: ST005 -> C01, ST006 -> C02."""
    first = ok(
        call(
            "escalate_to_coach",
            "P004",
            "parent",
            student_id="ST005",
            reason="wellbeing_concern",
            summary="Kabir seems stressed about exams.",
        )
    )
    second = ok(
        call(
            "escalate_to_coach",
            "P004",
            "parent",
            student_id="ST006",
            reason="mentor_change",
            summary="Anaya would like a new mentor.",
        )
    )
    assert first["task"] == {
        "task_id": "T-0001",
        "student_id": "ST005",
        "coach_id": "C01",
        "reason": "wellbeing_concern",
    }
    assert second["task"]["task_id"] == "T-0002"
    assert second["task"]["coach_id"] == "C02"
    entries = log_lines(log_path)
    assert [e["tool"] for e in entries] == ["escalate_to_coach", "escalate_to_coach"]
    assert (
        entries[0]["args"]["summary"] == "Kabir seems stressed about exams."
    )  # the coach needs it


def test_teen_can_escalate_without_repeating_their_id(call: Call) -> None:
    task = ok(
        call("escalate_to_coach", "ST013", "teen", reason="other", summary="I want to resume.")
    )["task"]
    assert (task["student_id"], task["coach_id"]) == ("ST013", "C03")


def test_escalation_needs_a_reason_and_a_summary(call: Call, log_path: Path) -> None:
    assert (
        error_code(call("escalate_to_coach", "P001", "parent", reason="other", summary="   "))
        == "invalid_request"
    )
    assert (
        error_code(call("escalate_to_coach", "P001", "parent", summary="Help")) == "invalid_request"
    )
    too_long = call("escalate_to_coach", "P001", "parent", reason="x" * 51, summary="Help")
    assert error_code(too_long) == "invalid_request"
    assert log_lines(log_path) == []


def test_feedback_is_recorded_with_unique_ids(call: Call, log_path: Path) -> None:
    first = ok(call("log_feedback", "ST010", "teen", text="The workshop was too fast."))
    second = ok(
        call("log_feedback", "P010", "parent", student_id="ST010", text="Thanks for the session!")
    )
    assert first == {"feedback": {"feedback_id": "FB-0001", "student_id": "ST010"}}
    assert second["feedback"]["feedback_id"] == "FB-0002"
    assert [e["args"]["text"] for e in log_lines(log_path)] == [
        "The workshop was too fast.",
        "Thanks for the session!",
    ]


def test_feedback_text_is_required_and_bounded(call: Call) -> None:
    assert error_code(call("log_feedback", "ST010", "teen", text="")) == "invalid_request"
    assert error_code(call("log_feedback", "ST010", "teen", text="x" * 2001)) == "invalid_request"
    ok(call("log_feedback", "ST010", "teen", text="x" * 2000))


def test_task_and_feedback_ids_are_counted_separately(call: Call) -> None:
    ok(call("log_feedback", "ST010", "teen", text="Good"))
    task = ok(call("escalate_to_coach", "ST010", "teen", reason="other", summary="Question"))[
        "task"
    ]
    assert task["task_id"] == "T-0001"
