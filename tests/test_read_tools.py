"""The read tools: correct data, and honesty where the data is doubtful.

"No wrong answers presented as right": a session whose record was never closed, a
session booked inside the winter break and a roadmap contradicted by a newer note all
come back with a warning instead of being presented as fact.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import Call, error_code, ok


def _session_ids(response: dict[str, Any]) -> list[str]:
    return [s["session_id"] for s in ok(response)["sessions"]]


# -- list_students ------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("aarav", ["ST003", "ST011"]),  # two students share a first name: both are listed
        ("AARAV", ["ST003", "ST011"]),
        ("  aarav   khanna ", ["ST011"]),  # stored as " aarav khanna"
        ("Khanna Aarav", ["ST011"]),  # word order does not matter
        ("Aarav M", ["ST003"]),  # a word may be just the start of a word
        ("D'Souza", ["ST014"]),
        ("dsouza", ["ST014"]),
        ("kiara d\u2019souza", ["ST014"]),  # curly apostrophe
        ("rav", []),  # middle of a word: no match
        ("Aarv", []),  # a typo is not silently "corrected"
        ("Diya", []),  # another coach's student
    ],
)
def test_name_filter(call: Call, name: str, expected: list[str]) -> None:
    students = ok(call("list_students", "C02", "coach", name=name))["students"]
    assert [s["student_id"] for s in students] == expected


def test_blank_name_means_no_filter(call: Call) -> None:
    assert len(ok(call("list_students", "C02", "coach", name="   "))["students"]) == 5


def test_name_without_letters_is_invalid(call: Call) -> None:
    assert error_code(call("list_students", "C02", "coach", name="!!!")) == "invalid_request"


def test_students_are_listed_with_the_cleaned_name(call: Call) -> None:
    students = ok(call("list_students", "P011", "parent"))["students"]
    assert students == [
        {
            "student_id": "ST011",
            "name": "Aarav Khanna",
            "grade": 11,
            "coach_id": "C02",
            "status": "active",
        }
    ]


# -- get_roadmap ----------------------------------------------------------------


def test_roadmap_contradicted_by_a_newer_progress_note_carries_a_warning(call: Call) -> None:
    """The roadmap (updated 2026-12-01) says ST002's prototype is done; progress note L057
    (2026-12-18) says it is still pending. The status is not silently trusted or changed."""
    roadmap = ok(call("get_roadmap", "P002", "parent", student_id="ST002"))
    milestones = {m["milestone_id"]: m for g in roadmap["goals"] for m in g["milestones"]}
    flagged = milestones["ST002-G1-M2"]
    assert flagged["status"] == "done"
    assert len(flagged["warnings"]) == 1
    assert "2026-12-18" in flagged["warnings"][0]
    assert "L057" in flagged["warnings"][0]
    assert "still pending" in flagged["warnings"][0]
    assert [mid for mid, m in milestones.items() if "warnings" in m] == ["ST002-G1-M2"]


def test_no_other_roadmap_carries_warnings(call: Call) -> None:
    for coach in ("C01", "C02", "C03"):
        for student in ok(call("list_students", coach, "coach"))["students"]:
            response = call("get_roadmap", coach, "coach", student_id=student["student_id"])
            if student["student_id"] in {"ST002", "ST015"}:
                continue
            assert "warnings" not in str(ok(response))


def test_student_without_roadmap_gets_not_found_not_an_empty_roadmap(call: Call) -> None:
    response = call("get_roadmap", "ST015", "teen")
    assert error_code(response) == "not_found"
    assert "no roadmap yet" in response["error"]["message"]


# -- list_sessions --------------------------------------------------------------


def test_upcoming_is_decided_by_the_clock_not_the_stale_status(call: Call) -> None:
    """S006 (15 Dec) still says "scheduled" but is in the past: it is not upcoming."""
    assert _session_ids(call("list_sessions", "P002", "parent", status="upcoming")) == ["S020"]


def test_past_session_never_closed_is_listed_as_past_with_a_warning(call: Call) -> None:
    sessions = ok(call("list_sessions", "P002", "parent", status="past"))["sessions"]
    assert [s["session_id"] for s in sessions] == ["S019", "S006", "S017", "S018"]
    s006 = sessions[1]
    assert s006["status"] == "scheduled"
    assert "never updated" in s006["warnings"][0]
    assert all("warnings" not in s for s in sessions if s["session_id"] != "S006")


def test_utc_session_later_today_is_upcoming_and_shown_in_ist(call: Call) -> None:
    """S007 is stored as 06:00Z = 11:30 IST today; "now" is 10:00 IST. Comparing the
    strings would wrongly call it past."""
    sessions = ok(call("list_sessions", "ST007", "teen", status="upcoming"))["sessions"]
    assert [s["session_id"] for s in sessions] == ["S007", "S040"]
    assert sessions[0]["start"] == "2026-12-21T11:30:00+05:30"


def test_utc_session_in_the_past_is_shown_in_ist(call: Call) -> None:
    sessions = ok(call("list_sessions", "ST010", "teen", status="past"))["sessions"]
    s008 = next(s for s in sessions if s["session_id"] == "S008")
    assert s008["start"] == "2026-12-20T18:00:00+05:30"


def test_cancelled_future_session_is_neither_upcoming_nor_past(call: Call) -> None:
    """S009 (23 Dec) was cancelled: it must not be offered as the next session."""
    assert _session_ids(call("list_sessions", "P005", "parent", status="upcoming")) == ["S028"]
    assert "S009" not in _session_ids(call("list_sessions", "P005", "parent", status="past"))
    everything = ok(call("list_sessions", "P005", "parent"))["sessions"]
    assert {s["session_id"]: s["status"] for s in everything}["S009"] == "cancelled"


def test_duplicated_session_appears_once(call: Call) -> None:
    assert _session_ids(call("list_sessions", "P012", "parent")) == ["S058", "S059", "S057", "S060"]


def test_session_inside_the_winter_break_carries_a_warning(call: Call) -> None:
    """S068 is booked on 3 January; F016 says no sessions run from 30 Dec to 3 Jan."""
    sessions = ok(call("list_sessions", "P015", "parent", status="upcoming"))["sessions"]
    assert [s["session_id"] for s in sessions] == ["S068"]
    assert "winter break" in sessions[0]["warnings"][0]


def test_sessions_are_sorted_and_every_time_is_in_ist(call: Call) -> None:
    for coach in ("C01", "C02", "C03"):
        for student in ok(call("list_students", coach, "coach"))["students"]:
            sessions = ok(call("list_sessions", coach, "coach", student_id=student["student_id"]))
            starts = [s["start"] for s in sessions["sessions"]]
            assert starts == sorted(starts)
            assert all(start.endswith("+05:30") for start in starts)


def test_session_shape_uses_the_family_summary_or_null(call: Call) -> None:
    sessions = ok(call("list_sessions", "P009", "parent"))["sessions"]
    by_id = {s["session_id"]: s for s in sessions}
    assert set(by_id["S011"]) == {
        "session_id",
        "student_id",
        "type",
        "mentor_name",
        "start",
        "duration_min",
        "status",
        "summary",
    }
    assert by_id["S011"]["summary"] is None  # null in the data
    assert by_id["S048"]["summary"] is None  # "" in the data
    assert by_id["S047"]["summary"] == "Practised presenting and got feedback."


@pytest.mark.parametrize("status", ["Upcoming", "all", "future", "cancelled"])
def test_unknown_status_filter_is_refused(call: Call, status: str) -> None:
    response = call("list_sessions", "ST001", "teen", status=status)
    assert error_code(response) == "invalid_request"
    assert "upcoming, past" in response["error"]["message"]


# -- get_progress ---------------------------------------------------------------


def test_progress_is_sorted_and_slash_dates_are_normalised(call: Call) -> None:
    entries = ok(call("get_progress", "P002", "parent"))["entries"]
    assert [(e["log_id"], e["date"]) for e in entries] == [
        ("L008", "2026-11-16"),
        ("L007", "2026-11-22"),
        ("L005", "2026-12-07"),
        ("L006", "2026-12-17"),  # stored as 17/12/2026
        ("L057", "2026-12-18"),
    ]


def test_progress_logged_under_a_lower_case_id_is_included(call: Call) -> None:
    entries = ok(call("get_progress", "P003", "parent"))["entries"]
    assert [e["log_id"] for e in entries] == ["L010", "L009", "L011", "L012"]


def test_range_is_inclusive_at_both_ends(call: Call) -> None:
    one_day = {"from": "2026-12-17", "to": "2026-12-17"}
    assert [
        e["log_id"] for e in ok(call("get_progress", "P002", "parent", **one_day))["entries"]
    ] == ["L006"]
    from_only = ok(call("get_progress", "P002", "parent", **{"from": "2026-12-07"}))["entries"]
    assert [e["log_id"] for e in from_only] == ["L005", "L006", "L057"]
    to_only = ok(call("get_progress", "P002", "parent", to="2026-11-22"))["entries"]
    assert [e["log_id"] for e in to_only] == ["L008", "L007"]


def test_empty_range_and_student_without_notes_return_an_empty_list(call: Call) -> None:
    assert ok(call("get_progress", "P002", "parent", **{"from": "2027-01-01"}))["entries"] == []
    assert ok(call("get_progress", "P015", "parent"))["entries"] == []


def test_reversed_range_is_refused(call: Call) -> None:
    response = call("get_progress", "P002", "parent", **{"from": "2026-12-31", "to": "2026-12-01"})
    assert error_code(response) == "invalid_request"


@pytest.mark.parametrize("bad", ["17/12/2026", "2026-12-01T00:00:00", "2026-02-30", "last week"])
def test_dates_must_be_iso(call: Call, bad: str) -> None:
    response = call("get_progress", "P002", "parent", **{"from": bad})
    assert error_code(response) == "invalid_request"
    assert "YYYY-MM-DD" in response["error"]["message"]
