"""State across calls, resets and restarts.

POST /reset must give the graders a clean slate. A restart must not: the actions log is
replayed so a reschedule a family was told about is still there afterwards.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from assistant_tools.dataset import DataError
from assistant_tools.service import ToolService
from assistant_tools.state import State
from tests.conftest import DATA_DIR, Call, log_lines, ok


def _move_s001(call: Call) -> None:
    ok(
        call(
            "reschedule_session",
            "P001",
            "parent",
            session_id="S001",
            new_datetime="2026-12-23T17:00:00+05:30",
        )
    )


def test_reset_restores_the_data_and_clears_the_log(
    call: Call, service: ToolService, log_path: Path
) -> None:
    _move_s001(call)
    ok(call("escalate_to_coach", "P001", "parent", reason="other", summary="Question"))
    assert len(log_lines(log_path)) == 2

    assert service.reset()["ok"] is True
    assert log_path.read_text(encoding="utf-8") == ""
    upcoming = ok(call("list_sessions", "P001", "parent", status="upcoming"))["sessions"]
    assert upcoming[0]["start"] == "2026-12-22T18:00:00+05:30"
    task = ok(call("escalate_to_coach", "P001", "parent", reason="other", summary="Again"))["task"]
    assert task["task_id"] == "T-0001"  # numbering restarts with the log


def test_reset_restores_the_monthly_reschedule_allowance(call: Call, service: ToolService) -> None:
    for new in (
        "2026-12-23T17:00:00+05:30",
        "2026-12-24T17:00:00+05:30",
        "2026-12-28T17:00:00+05:30",
    ):
        ok(call("reschedule_session", "P001", "parent", session_id="S001", new_datetime=new))
    service.reset()
    _move_s001(call)


def test_restart_replays_the_log(call: Call, log_path: Path) -> None:
    _move_s001(call)
    ok(call("log_feedback", "P001", "parent", text="Thanks"))

    restarted = ToolService(State(DATA_DIR, log_path))
    response = restarted.call(
        "list_sessions",
        {"caller_id": "P001", "role": "parent", "args": {"status": "upcoming"}},
    )
    assert ok(response)["sessions"][0]["start"] == "2026-12-23T17:00:00+05:30"
    feedback = restarted.call(
        "log_feedback", {"caller_id": "P001", "role": "parent", "args": {"text": "More"}}
    )
    assert ok(feedback)["feedback"]["feedback_id"] == "FB-0002"  # IDs continue after a restart


def test_blank_lines_in_the_log_are_skipped(log_path: Path) -> None:
    entry = {"seq": 1, "tool": "log_feedback", "student_id": "ST010", "result": {}}
    log_path.write_text("\n" + json.dumps(entry) + "\n\n", encoding="utf-8")
    assert len(State(DATA_DIR, log_path).log.entries) == 1


def test_corrupt_log_stops_the_service_instead_of_guessing(log_path: Path) -> None:
    log_path.write_text('{"tool": "log_feedback"}\nnot json\n', encoding="utf-8")
    with pytest.raises(DataError, match="line 2"):
        State(DATA_DIR, log_path)


def test_log_that_does_not_fit_the_data_stops_the_service(log_path: Path) -> None:
    entry = {"seq": 1, "tool": "reschedule_session", "result": {"session": {"session_id": "S999"}}}
    log_path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
    with pytest.raises(DataError, match="cannot be replayed"):
        State(DATA_DIR, log_path)


def test_reset_with_broken_data_keeps_the_running_state(
    data_copy: Callable[..., Path], tmp_path: Path
) -> None:
    folder = data_copy()
    state = State(folder, tmp_path / "log.jsonl")
    (folder / "sessions.json").write_text("[", encoding="utf-8")
    with pytest.raises(DataError):
        state.reset()
    assert "S001" in state.sessions  # still serving the last good data


def test_monthly_count_uses_the_calendar_month_in_ist(log_path: Path) -> None:
    def entry(seq: int, at: str) -> str:
        moved = {"session_id": "S001", "start": "2026-12-23T17:00:00+05:30"}
        record = {
            "seq": seq,
            "at": at,
            "tool": "reschedule_session",
            "student_id": "ST001",
            "result": {"session": moved},
        }
        return json.dumps(record) + "\n"

    log_path.write_text(
        entry(1, "2026-11-30T23:59:00+05:30")  # November
        + entry(2, "2026-11-30T18:45:00Z")  # 1 December 00:15 in IST
        + entry(3, "2026-12-21T10:00:00+05:30"),
        encoding="utf-8",
    )
    state = State(DATA_DIR, log_path)
    december = datetime.fromisoformat("2026-12-21T10:00:00+05:30")
    assert state.count("reschedule_session", "ST001", december) == 2
    assert state.count("reschedule_session", "ST002", december) == 0
