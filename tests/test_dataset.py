"""What I found in the data, and what the loader does about each finding.

Each test names the record it is about, so the data problem can be checked by hand.
The loader also has to refuse data it cannot fix safely rather than guess.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from assistant_tools.dataset import DataError, Dataset, Session, Student, load_dataset

DataCopy = Callable[..., Path]


def test_now_comes_from_meta_json_not_the_system_clock(dataset: Dataset) -> None:
    assert dataset.now.isoformat() == "2026-12-21T10:00:00+05:30"
    assert dataset.tz.utcoffset(None).total_seconds() == 5.5 * 3600  # type: ignore[union-attr]


def test_every_cleaning_step_is_reported(dataset: Dataset) -> None:
    assert dataset.issues == (
        "student ST011: name ' aarav khanna' read as 'Aarav Khanna'",
        "session S057 appears twice (identical); kept one copy",
        "session S007: start '2026-12-21T06:00:00Z' is not in IST; in IST it is "
        "2026-12-21T11:30:00+05:30",
        "session S008: start '2026-12-20T12:30:00Z' is not in IST; in IST it is "
        "2026-12-20T18:00:00+05:30",
        "student ST015 has no roadmap yet",
        "progress log L006: date '17/12/2026' read as 2026-12-17 (day first)",
        "progress log L010: ID 'st003' read as 'ST003'",
        "progress log L023: date '07/12/2026' read as 2026-12-07 (day first)",
        "progress log L042: date '09/11/2026' read as 2026-11-09 (day first)",
        "FAQ F002 (2025-08-10) is superseded by F017 (2026-09-01); only F017 is searchable",
        "FAQ F003 (2025-06-01) is superseded by F018 (2026-07-15); only F018 is searchable",
    )


def test_messy_name_is_trimmed_and_capitalised(dataset: Dataset) -> None:
    assert dataset.students["ST011"].name == "Aarav Khanna"


def test_mixed_case_names_are_left_alone(dataset: Dataset) -> None:
    """Re-casing "Kiara D'Souza" could break it; only all-lower/all-upper names are fixed."""
    assert dataset.students["ST014"].name == "Kiara D'Souza"


def test_duplicate_session_s057_is_kept_once(dataset: Dataset) -> None:
    assert sum(1 for sid in dataset.sessions if sid == "S057") == 1
    assert len(dataset.sessions) == 68  # 69 rows in sessions.json


def test_utc_timestamps_are_the_same_instant_shown_in_ist(dataset: Dataset) -> None:
    assert dataset.sessions["S007"].start.isoformat() == "2026-12-21T11:30:00+05:30"
    assert dataset.sessions["S008"].start.isoformat() == "2026-12-20T18:00:00+05:30"


def test_slash_dates_are_read_day_first(dataset: Dataset) -> None:
    """17/12/2026 only works day-first, so 07/12/2026 is 7 December, not 12 July."""
    by_id = {entry.log_id: entry for entry in dataset.progress}
    assert by_id["L006"].logged_on == date(2026, 12, 17)
    assert by_id["L023"].logged_on == date(2026, 12, 7)
    assert by_id["L042"].logged_on == date(2026, 11, 9)


def test_lower_case_student_id_in_progress_log_is_normalised(dataset: Dataset) -> None:
    entry = next(e for e in dataset.progress if e.log_id == "L010")
    assert entry.student_id == "ST003"


def test_progress_is_sorted_by_date_then_id(dataset: Dataset) -> None:
    keys = [(entry.logged_on, entry.log_id) for entry in dataset.progress]
    assert keys == sorted(keys)


def test_superseded_faqs_are_dropped_and_internal_ones_kept(dataset: Dataset) -> None:
    ids = {faq.faq_id for faq in dataset.faqs}
    assert "F002" not in ids
    assert "F017" in ids
    assert "F003" not in ids
    assert "F018" in ids
    assert {"F020", "F021"} <= ids
    assert {faq.audience for faq in dataset.faqs if faq.faq_id in {"F020", "F021"}} == {"internal"}


def test_empty_family_summaries_become_null(dataset: Dataset) -> None:
    assert dataset.sessions["S001"].summary is None  # ""
    assert dataset.sessions["S011"].summary is None  # null
    assert dataset.sessions["S010"].summary == "Presented app wireframes and got feedback."


@pytest.mark.parametrize(
    ("record_type", "private_fields"),
    [
        (Student, {"phone"}),
        (Session, {"internal_note", "summary_for_family"}),
    ],
)
def test_private_fields_are_never_loaded(record_type: type, private_fields: set[str]) -> None:
    """A value the service never holds is a value it can never leak."""
    names = {field.name for field in dataclasses.fields(record_type)}
    assert not names & private_fields


def test_parent_and_coach_records_hold_only_ids(dataset: Dataset) -> None:
    for parent in dataset.parents.values():
        assert {f.name for f in dataclasses.fields(parent)} == {"parent_id", "student_ids"}
    for coach in dataset.coaches.values():
        assert {f.name for f in dataclasses.fields(coach)} == {"coach_id", "student_ids"}


# -- data the loader must refuse rather than guess about ---------------------


def _edit_row(
    rows: list[dict[str, Any]], key: str, value: str, **changes: Any
) -> list[dict[str, Any]]:
    for row in rows:
        if row[key] == value:
            row.update(changes)
    return rows


def test_conflicting_duplicate_ids_stop_the_load(data_copy: DataCopy) -> None:
    def add_conflict(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        twin = dict(
            next(r for r in rows if r["session_id"] == "S001"), start="2026-12-23T18:00:00+05:30"
        )
        return [*rows, twin]

    with pytest.raises(DataError, match="S001 appears twice with different contents"):
        load_dataset(data_copy("sessions.json", add_conflict))


def test_unreadable_date_stops_the_load(data_copy: DataCopy) -> None:
    folder = data_copy(
        "progress_logs.json", lambda rows: _edit_row(rows, "log_id", "L001", date="30th Oct")
    )
    with pytest.raises(DataError, match="L001: unreadable date '30th Oct'"):
        load_dataset(folder)


def test_unreadable_session_time_stops_the_load(data_copy: DataCopy) -> None:
    folder = data_copy(
        "sessions.json", lambda rows: _edit_row(rows, "session_id", "S001", start="soon")
    )
    with pytest.raises(DataError, match="S001: unreadable start time"):
        load_dataset(folder)


def test_student_with_unknown_coach_stops_the_load(data_copy: DataCopy) -> None:
    folder = data_copy(
        "students.json", lambda rows: _edit_row(rows, "student_id", "ST001", coach_id="C99")
    )
    with pytest.raises(DataError, match="coach C99 does not exist"):
        load_dataset(folder)


def test_missing_field_and_wrong_type_stop_the_load(data_copy: DataCopy) -> None:
    def drop_grade(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        del rows[0]["grade"]
        return rows

    with pytest.raises(DataError, match="missing field 'grade'"):
        load_dataset(data_copy("students.json", drop_grade))
    folder = data_copy(
        "students.json", lambda rows: _edit_row(rows, "student_id", "ST001", grade="8")
    )
    with pytest.raises(DataError, match="'grade' should be a whole number"):
        load_dataset(folder)


def test_missing_or_broken_files_stop_the_load(data_copy: DataCopy) -> None:
    folder = data_copy()
    (folder / "faqs.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(DataError, match="not valid JSON"):
        load_dataset(folder)
    (folder / "faqs.json").unlink()
    with pytest.raises(DataError, match="file not found"):
        load_dataset(folder)


def test_now_without_offset_stops_the_load(data_copy: DataCopy) -> None:
    folder = data_copy("meta.json", lambda meta: {**meta, "now": "2026-12-21T10:00:00"})
    with pytest.raises(DataError, match="needs a UTC offset"):
        load_dataset(folder)


def test_one_sided_parent_link_is_reported(data_copy: DataCopy) -> None:
    folder = data_copy(
        "parents.json",
        lambda rows: _edit_row(rows, "parent_id", "P001", student_ids=["ST001", "ST002"]),
    )
    issues = load_dataset(folder).issues
    assert (
        "parent P001 lists student ST002, but the student does not list that parent; "
        "the link is ignored"
    ) in issues


def test_unknown_faq_audience_is_reported(data_copy: DataCopy) -> None:
    folder = data_copy("faqs.json", lambda rows: _edit_row(rows, "faq_id", "F001", audience="beta"))
    assert "FAQ F001: unknown audience 'beta'; shown to nobody" in load_dataset(folder).issues


@pytest.mark.parametrize(
    ("filename", "edit", "message"),
    [
        ("students.json", lambda rows: {"students": rows}, "expected a list of objects"),
        ("meta.json", lambda meta: [meta], "meta.json: expected an object"),
        ("meta.json", lambda meta: {**meta, "now": "Monday"}, "'now' is not an ISO 8601"),
        (
            "sessions.json",
            lambda rows: _edit_row(rows, "session_id", "S001", duration_min=0),
            "S001: duration_min must be positive, got 0",
        ),
        (
            "students.json",
            lambda rows: _edit_row(rows, "student_id", "ST001", name=5),
            "'name' should be text",
        ),
        (
            "sessions.json",
            lambda rows: _edit_row(rows, "session_id", "S001", summary_for_family=5),
            "'summary_for_family' should be text or null",
        ),
        (
            "parents.json",
            lambda rows: _edit_row(rows, "parent_id", "P001", student_ids="ST001"),
            "'student_ids' has an unexpected shape",
        ),
    ],
    ids=[
        "not-a-list",
        "meta-not-object",
        "now-unreadable",
        "zero-duration",
        "name-not-text",
        "summary-not-text",
        "ids-not-a-list",
    ],
)
def test_malformed_data_stops_the_load(
    data_copy: DataCopy, filename: str, edit: Callable[[Any], Any], message: str
) -> None:
    with pytest.raises(DataError, match=message):
        load_dataset(data_copy(filename, edit))


@pytest.mark.parametrize(
    ("filename", "edit", "issue"),
    [
        (
            "students.json",
            lambda rows: _edit_row(rows, "student_id", "ST001", parent_ids=["P001", "P002"]),
            "student ST001 lists parent P002, but that parent does not list the student",
        ),
        (
            "coaches.json",
            lambda rows: _edit_row(rows, "coach_id", "C01", student_ids=["ST001", "ST003"]),
            "coach C01 lists student ST003, but the student has a different coach",
        ),
        (
            "sessions.json",
            lambda rows: _edit_row(rows, "session_id", "S001", student_id="ST099"),
            "session S001: unknown student ST099; nobody can see it",
        ),
        (
            "progress_logs.json",
            lambda rows: _edit_row(rows, "log_id", "L001", student_id="ST099"),
            "progress log L001: unknown student ST099; nobody can see it",
        ),
    ],
    ids=["student-to-parent", "coach-to-student", "session-orphan", "progress-orphan"],
)
def test_records_that_disagree_are_reported_and_grant_nothing(
    data_copy: DataCopy, filename: str, edit: Callable[[Any], Any], issue: str
) -> None:
    issues = load_dataset(data_copy(filename, edit)).issues
    assert any(found.startswith(issue) for found in issues), issues
