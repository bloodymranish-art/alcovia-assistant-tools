"""The actions log: an append-only JSON Lines file with one line per successful action.

The three action tools send nothing to anyone; this file is their only effect outside
the process. Each line is written and flushed to disk *before* the in-memory state
changes (write-ahead), and the file is replayed at startup, so a crash or restart never
silently undoes a reschedule that a family was told about.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .dataset import DataError

Entry = dict[str, Any]


class ActionLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._entries = self._read()

    @property
    def entries(self) -> tuple[Entry, ...]:
        return tuple(self._entries)

    def append(self, entry: Entry) -> None:
        line = json.dumps(entry, ensure_ascii=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")
            file.flush()
            os.fsync(file.fileno())
        self._entries.append(entry)

    def clear(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("", encoding="utf-8")
        self._entries = []

    def _read(self) -> list[Entry]:
        if not self.path.exists():
            return []
        entries = []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                entry = None
            if not isinstance(entry, dict):
                raise DataError(
                    f"{self.path}, line {number}: not a JSON object. Fix or delete the file "
                    "(or call POST /reset on a running service) to start clean."
                )
            entries.append(entry)
        return entries
