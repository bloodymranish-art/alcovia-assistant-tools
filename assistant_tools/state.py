"""The live state: the dataset as loaded, with every logged action applied on top.

Only sessions change (a reschedule moves one). Escalations and feedback have no read
tool, so they live only in the actions log, which is also what the monthly reschedule
limit and the task/feedback IDs are counted from: one source of truth.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path

from .action_log import ActionLog, Entry
from .dataset import DataError, Dataset, Session, load_dataset
from .timeutil import parse_instant


class State:
    def __init__(self, data_dir: Path, log_path: Path) -> None:
        self._data_dir = data_dir
        self.log = ActionLog(log_path)
        self.dataset: Dataset
        self.sessions: dict[str, Session]
        self._start_from(load_dataset(data_dir))

    def reset(self) -> None:
        """Reload the original dataset from disk and clear the actions log."""
        dataset = load_dataset(self._data_dir)  # load first: broken data keeps the old state
        self.log.clear()
        self._start_from(dataset)

    def record(self, entry: Entry) -> None:
        """Make an action real: write it to the log first, then apply it in memory."""
        self.log.append(entry)
        self._apply(entry)

    def count(self, tool: str, student_id: str, month_of: datetime) -> int:
        """Successful calls of ``tool`` for ``student_id`` in the calendar month of ``month_of``."""
        tz = self.dataset.tz
        month = (month_of.astimezone(tz).year, month_of.astimezone(tz).month)
        total = 0
        for entry in self.log.entries:
            if entry.get("tool") != tool or entry.get("student_id") != student_id:
                continue
            at = parse_instant(str(entry.get("at")), tz).astimezone(tz)
            if (at.year, at.month) == month:
                total += 1
        return total

    def next_id(self, tool: str, prefix: str) -> str:
        """IDs like T-0001: unique because the log only ever grows (until a reset)."""
        made = sum(1 for entry in self.log.entries if entry.get("tool") == tool)
        return f"{prefix}-{made + 1:04d}"

    def _start_from(self, dataset: Dataset) -> None:
        self.dataset = dataset
        self.sessions = dict(dataset.sessions)
        for entry in self.log.entries:
            self._apply(entry)

    def _apply(self, entry: Entry) -> None:
        """Apply one logged action. The same code serves live calls and startup replay."""
        if entry.get("tool") != "reschedule_session":
            return
        try:
            moved = entry["result"]["session"]
            session = self.sessions[moved["session_id"]]
            new_start = parse_instant(moved["start"], self.dataset.tz)
        except (KeyError, TypeError, ValueError):
            raise DataError(
                f"actions log entry {entry.get('seq')!r} cannot be replayed onto this dataset; "
                "delete the log or call POST /reset to start clean"
            ) from None
        self.sessions[session.session_id] = replace(session, start=new_start)
