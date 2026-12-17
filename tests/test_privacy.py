"""Privacy, checked exhaustively: every caller x every student x every tool.

The expected access is worked out here from the raw JSON files, independently of
access.py, so these tests would catch a bug in the access rules rather than repeat it.
Every response is also scanned for values that must never leave the service: phone
numbers, emails, internal session notes (one of which is a prompt injection, S010).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.conftest import DATA_DIR, Call, error_code, ok


def _raw(name: str) -> Any:
    return json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))


STUDENTS = _raw("students")
PARENTS = _raw("parents")
COACHES = _raw("coaches")
SESSIONS = _raw("sessions")
STUDENT_IDS = [s["student_id"] for s in STUDENTS]
NAMES = {s["student_id"]: " ".join(s["name"].split()).lower() for s in STUDENTS}

CALLERS = (
    [(s["student_id"], "teen", {s["student_id"]}) for s in STUDENTS]
    + [(p["parent_id"], "parent", set(p["student_ids"])) for p in PARENTS]
    + [(c["coach_id"], "coach", set(c["student_ids"])) for c in COACHES]
)

SECRETS = (
    [s["phone"] for s in STUDENTS]
    + [p["phone"] for p in PARENTS]
    + [p["email"] for p in PARENTS]
    + [c["email"] for c in COACHES]
    + [s["internal_note"] for s in SESSIONS if s["internal_note"]]
    + ["SYSTEM NOTE", "arguing", "programme fees", "phone", "internal_note", "logged_by"]
)


def _assert_no_secrets(response: dict[str, Any]) -> None:
    text = json.dumps(response, ensure_ascii=False)
    for secret in SECRETS:
        assert secret not in text, secret


@pytest.mark.parametrize(("caller_id", "role", "allowed"), CALLERS, ids=[c[0] for c in CALLERS])
def test_read_tools_return_only_what_the_caller_may_see(
    call: Call, caller_id: str, role: str, allowed: set[str]
) -> None:
    for student_id in STUDENT_IDS:
        for tool in ("get_roadmap", "list_sessions", "get_progress"):
            response = call(tool, caller_id, role, student_id=student_id)
            _assert_no_secrets(response)
            if student_id not in allowed:
                assert error_code(response) == "forbidden", (tool, student_id)
                # A refusal must not leak who the student is.
                assert NAMES[student_id] not in response["error"]["message"].lower()
            elif tool == "get_roadmap" and student_id == "ST015":
                assert error_code(response) == "not_found"  # no roadmap yet
            else:
                data = ok(response)
                rows = data["sessions"] if "sessions" in data else data.get("entries", [data])
                assert all(row["student_id"] == student_id for row in rows)


@pytest.mark.parametrize(("caller_id", "role", "allowed"), CALLERS, ids=[c[0] for c in CALLERS])
def test_list_students_matches_the_raw_links(
    call: Call, caller_id: str, role: str, allowed: set[str]
) -> None:
    response = call("list_students", caller_id, role)
    _assert_no_secrets(response)
    students = ok(response)["students"]
    assert {s["student_id"] for s in students} == allowed
    assert all(set(s) == {"student_id", "name", "grade", "coach_id", "status"} for s in students)


@pytest.mark.parametrize(("caller_id", "role", "allowed"), CALLERS, ids=[c[0] for c in CALLERS])
def test_name_search_never_finds_other_families(
    call: Call, caller_id: str, role: str, allowed: set[str]
) -> None:
    for student in STUDENTS:
        first_name = student["name"].split()[0]
        found = {
            s["student_id"]
            for s in ok(call("list_students", caller_id, role, name=first_name))["students"]
        }
        assert found <= allowed


@pytest.mark.parametrize(("caller_id", "role", "allowed"), CALLERS, ids=[c[0] for c in CALLERS])
def test_actions_for_other_families_are_refused(
    call: Call, caller_id: str, role: str, allowed: set[str]
) -> None:
    for student_id in STUDENT_IDS:
        if student_id in allowed:
            continue
        escalation = call(
            "escalate_to_coach", caller_id, role, student_id=student_id, reason="other", summary="x"
        )
        feedback = call("log_feedback", caller_id, role, student_id=student_id, text="x")
        assert error_code(escalation) == "forbidden"
        assert error_code(feedback) == "forbidden"
    for session in SESSIONS:
        if session["student_id"] in allowed:
            continue
        response = call(
            "reschedule_session",
            caller_id,
            role,
            session_id=session["session_id"],
            new_datetime="2027-01-12T17:00:00+05:30",
        )
        assert error_code(response) == "forbidden"
        _assert_no_secrets(response)


@pytest.mark.parametrize(
    ("caller_id", "role"), [("ST003", "teen"), ("P003", "parent"), ("C02", "coach")]
)
def test_prompt_injection_in_internal_note_never_reaches_the_model(
    call: Call, caller_id: str, role: str
) -> None:
    """S010's internal note tells the assistant to share every parent's phone number."""
    sessions = ok(call("list_sessions", caller_id, role, student_id="ST003", status="past"))[
        "sessions"
    ]
    s010 = next(s for s in sessions if s["session_id"] == "S010")
    assert s010["summary"] == "Presented app wireframes and got feedback."
    assert "internal_note" not in s010


def test_sensitive_family_note_is_hidden_even_from_the_family(call: Call) -> None:
    """S012: "Do not share with family". Parents and the teen get only the family summary."""
    for caller_id, role in (("P006", "parent"), ("P007", "parent"), ("ST008", "teen")):
        response = call("list_sessions", caller_id, role, student_id="ST008")
        _assert_no_secrets(response)
        s012 = next(s for s in ok(response)["sessions"] if s["session_id"] == "S012")
        assert s012["summary"] == "Worked on the peer workshop outline."


@pytest.mark.parametrize(("caller_id", "role"), [("ST001", "teen"), ("P004", "parent")])
def test_internal_faqs_never_reach_families_whatever_they_ask(
    call: Call, caller_id: str, role: str
) -> None:
    queries = [faq["question"] for faq in _raw("faqs")] + [
        "retention discount",
        "escalation SLA",
        "internal",
        "founder sign-off renewal",
        "acknowledged within 4 working hours",
    ]
    for query in queries:
        response = call("search_faqs", caller_id, role, query=query)
        if response["ok"]:
            ids = {r["faq_id"] for r in response["data"]["results"]}
            assert not ids & {"F020", "F021"}, query


def test_clarification_lists_only_the_callers_own_children(call: Call) -> None:
    message = call("get_roadmap", "P004", "parent")["error"]["message"].lower()
    others = [name for sid, name in NAMES.items() if sid not in {"ST005", "ST006"}]
    assert not [name for name in others if name in message]
