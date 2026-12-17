"""Who may act for whom, and how identity is checked.

The caller's identity comes from the app (caller_id + role) and is checked against the
data on every call; tool arguments can never change it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from assistant_tools.access import Caller, can_act_for, can_see_faq
from assistant_tools.dataset import Dataset
from assistant_tools.service import ToolService
from assistant_tools.state import State
from tests.conftest import Call, error_code, ok


def _ids(response: dict[str, Any]) -> list[str]:
    return [student["student_id"] for student in ok(response)["students"]]


def test_teen_can_act_only_for_themselves(call: Call) -> None:
    assert _ids(call("list_students", "ST005", "teen")) == ["ST005"]
    assert error_code(call("get_roadmap", "ST005", "teen", student_id="ST006")) == "forbidden"


def test_parent_with_two_children_sees_both(call: Call) -> None:
    assert _ids(call("list_students", "P004", "parent")) == ["ST005", "ST006"]
    ok(call("get_roadmap", "P004", "parent", student_id="ST005"))
    ok(call("get_roadmap", "P004", "parent", student_id="ST006"))


def test_both_parents_of_one_child_have_access(call: Call) -> None:
    """ST008 Tara Nair has two parents, P006 and P007."""
    assert _ids(call("list_students", "P006", "parent")) == ["ST008"]
    assert _ids(call("list_students", "P007", "parent")) == ["ST008"]


def test_parent_cannot_reach_another_family(call: Call) -> None:
    for tool in ("get_roadmap", "list_sessions", "get_progress"):
        assert error_code(call(tool, "P001", "parent", student_id="ST002")) == "forbidden"


def test_coach_sees_exactly_their_assigned_students(call: Call) -> None:
    assert _ids(call("list_students", "C02", "coach")) == [
        "ST003",
        "ST006",
        "ST009",
        "ST011",
        "ST014",
    ]
    assert error_code(call("get_progress", "C02", "coach", student_id="ST001")) == "forbidden"


def test_paused_student_stays_visible_with_their_status(call: Call) -> None:
    """ST013 is paused. Pausing changes nothing about who may see them."""
    students = ok(call("list_students", "C03", "coach"))["students"]
    assert {s["student_id"]: s["status"] for s in students}["ST013"] == "paused"
    ok(call("get_roadmap", "ST013", "teen", student_id="ST013"))


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [
        ("P001", "teen"),  # a parent ID claiming to be a teen
        ("ST001", "parent"),  # a teen claiming to be a parent
        ("P001", "coach"),  # a parent claiming to be a coach
        ("C01", "parent"),
        ("P999", "parent"),  # nobody
        ("P001", "admin"),  # a role that does not exist
        ("p001", "parent"),  # identity is matched exactly
    ],
)
def test_identity_that_does_not_match_the_data_is_forbidden(
    call: Call, caller_id: str, role: str
) -> None:
    assert error_code(call("list_students", caller_id, role)) == "forbidden"


@pytest.mark.parametrize(
    "body",
    [
        {"role": "parent", "args": {}},
        {"caller_id": "P001", "args": {}},
        {"caller_id": "", "role": "parent"},
        {"caller_id": 1, "role": "parent"},
        {"caller_id": "P001", "role": ["parent"]},
        ["P001", "parent"],
        "P001",
        None,
    ],
)
def test_malformed_envelope_is_an_invalid_request(service: ToolService, body: Any) -> None:
    assert error_code(service.call("list_students", body)) == "invalid_request"


def test_identity_inside_args_is_refused_not_obeyed(service: ToolService) -> None:
    """A tricked model might put someone else's identity into the arguments."""
    args = {"student_id": "ST002", "caller_id": "P002", "role": "parent"}
    response = service.call("get_roadmap", {"caller_id": "P001", "role": "parent", "args": args})
    assert error_code(response) == "invalid_request"
    assert "caller_id" in response["error"]["message"]


def test_unknown_student_is_not_found_but_someone_elses_is_forbidden(call: Call) -> None:
    assert error_code(call("get_roadmap", "P001", "parent", student_id="ST999")) == "not_found"
    assert error_code(call("get_roadmap", "P001", "parent", student_id="ST002")) == "forbidden"


def test_access_is_checked_before_revealing_that_a_roadmap_is_missing(call: Call) -> None:
    """ST015 has no roadmap. Only ST015's own family may learn that."""
    assert error_code(call("get_roadmap", "P001", "parent", student_id="ST015")) == "forbidden"
    assert error_code(call("get_roadmap", "P015", "parent", student_id="ST015")) == "not_found"


def test_student_id_can_be_left_out_when_there_is_only_one_choice(call: Call) -> None:
    assert ok(call("get_roadmap", "ST001", "teen"))["student_id"] == "ST001"
    assert ok(call("get_roadmap", "P012", "parent"))["student_id"] == "ST012"


def test_leaving_out_student_id_with_several_children_asks_which_one(call: Call) -> None:
    response = call("list_sessions", "P004", "parent", status="upcoming")
    assert error_code(response) == "needs_clarification"
    message = response["error"]["message"]
    assert "Kabir Sethi (ST005)" in message
    assert "Anaya Sethi (ST006)" in message


def test_coach_must_always_say_which_student(call: Call) -> None:
    for tool in ("get_roadmap", "list_sessions", "get_progress", "log_feedback"):
        args = {"text": "Great workshop"} if tool == "log_feedback" else {}
        assert error_code(call(tool, "C01", "coach", **args)) == "needs_clarification"


def test_link_stated_on_one_side_only_grants_nothing(
    data_copy: Callable[..., Path], tmp_path: Path
) -> None:
    """If parents.json says P001 has ST002 but students.json disagrees, P001 gets nothing."""

    def claim_st002(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        next(r for r in rows if r["parent_id"] == "P001")["student_ids"].append("ST002")
        return rows

    service = ToolService(State(data_copy("parents.json", claim_st002), tmp_path / "log.jsonl"))
    response = service.call(
        "get_roadmap", {"caller_id": "P001", "role": "parent", "args": {"student_id": "ST002"}}
    )
    assert error_code(response) == "forbidden"


def test_internal_faqs_are_for_coaches_only(dataset: Dataset) -> None:
    internal = next(faq for faq in dataset.faqs if faq.faq_id == "F020")
    public = next(faq for faq in dataset.faqs if faq.faq_id == "F004")
    assert can_see_faq(Caller("C01", "coach"), internal)
    assert not can_see_faq(Caller("P001", "parent"), internal)
    assert not can_see_faq(Caller("ST001", "teen"), internal)
    assert all(can_see_faq(Caller(c, r), public) for c, r in [("C01", "coach"), ("ST001", "teen")])


def test_faq_with_an_unknown_audience_is_shown_to_nobody(
    data_copy: Callable[..., Path], tmp_path: Path
) -> None:
    """Fail closed: a new audience value (say "beta") must not default to "everyone"."""

    def mark_beta(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        next(r for r in rows if r["faq_id"] == "F001")["audience"] = "beta"
        return rows

    service = ToolService(State(data_copy("faqs.json", mark_beta), tmp_path / "log.jsonl"))
    for caller_id, role in [("C01", "coach"), ("P001", "parent"), ("ST001", "teen")]:
        response = service.call(
            "search_faqs",
            {"caller_id": caller_id, "role": role, "args": {"query": "What is the programme?"}},
        )
        assert "F001" not in [faq["faq_id"] for faq in ok(response)["results"]]


def test_caller_linked_to_no_student_is_forbidden_not_asked_to_choose(
    data_copy: Callable[..., Path], tmp_path: Path
) -> None:
    def add_new_coach(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [*rows, {"coach_id": "C04", "name": "New Coach", "student_ids": []}]

    service = ToolService(State(data_copy("coaches.json", add_new_coach), tmp_path / "log.jsonl"))
    listed = service.call("list_students", {"caller_id": "C04", "role": "coach"})
    assert ok(listed) == {"students": []}
    sessions = service.call("list_sessions", {"caller_id": "C04", "role": "coach"})
    assert error_code(sessions) == "forbidden"
    assert "not linked to any student" in sessions["error"]["message"]


def test_access_check_refuses_unknown_students_and_roles(dataset: Dataset) -> None:
    assert not can_act_for(dataset, Caller("P001", "parent"), "ST999")
    assert not can_act_for(dataset, Caller("ST001", "admin"), "ST001")
