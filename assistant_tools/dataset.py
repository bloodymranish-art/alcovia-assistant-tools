"""Load the JSON dataset, clean it, and turn it into typed, read-only records.

Messy data is fixed here, once, so the tools only ever see clean records:

- IDs are trimmed and upper-cased (``st003`` -> ``ST003``).
- Names lose stray whitespace; an all-lower-case name is capitalised (`` aarav khanna``).
- ``DD/MM/YYYY`` dates become ISO dates; timestamps become timezone-aware.
- Exact duplicate records are collapsed (session ``S057`` appears twice).
- An FAQ answered twice keeps only its newest version (F017 replaces F002, F018 replaces F003).

Two rules decide what is kept at all:

- Fields that no tool may ever return (phone numbers, emails, internal session notes)
  are not loaded. Code that never holds a value cannot leak it.
- If the data is wrong in a way code cannot fix safely (two different records with one
  ID, an unreadable date), loading fails with a clear message instead of guessing.

Every fix is recorded in ``Dataset.issues``, which the service logs at startup.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from .timeutil import format_instant, parse_instant, parse_record_date

Record = Mapping[str, Any]


class DataError(Exception):
    """The dataset is broken in a way the service must not guess around."""


@dataclass(frozen=True)
class Student:
    student_id: str
    name: str
    grade: int
    coach_id: str
    parent_ids: frozenset[str]
    status: str
    joined_on: date


@dataclass(frozen=True)
class Parent:
    parent_id: str
    student_ids: frozenset[str]


@dataclass(frozen=True)
class Coach:
    coach_id: str
    student_ids: frozenset[str]


@dataclass(frozen=True)
class Session:
    session_id: str
    student_id: str
    mentor_id: str
    mentor_name: str
    type: str
    start: datetime
    duration_min: int
    status: str
    summary: str | None  # the family-facing note; the internal note is never loaded

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_min)


@dataclass(frozen=True)
class Milestone:
    milestone_id: str
    title: str
    status: str
    due_date: date


@dataclass(frozen=True)
class Goal:
    goal_id: str
    title: str
    milestones: tuple[Milestone, ...]


@dataclass(frozen=True)
class Roadmap:
    student_id: str
    updated_at: date
    goals: tuple[Goal, ...]


@dataclass(frozen=True)
class ProgressEntry:
    log_id: str
    student_id: str
    logged_on: date
    text: str


@dataclass(frozen=True)
class Faq:
    faq_id: str
    question: str
    answer: str
    updated_at: date
    audience: str  # "all", or "internal" (staff only)


@dataclass(frozen=True)
class Dataset:
    now: datetime
    students: Mapping[str, Student]
    parents: Mapping[str, Parent]
    coaches: Mapping[str, Coach]
    sessions: Mapping[str, Session]
    roadmaps: Mapping[str, Roadmap]
    progress: tuple[ProgressEntry, ...]  # sorted by date, then log_id
    faqs: tuple[Faq, ...]  # current versions only
    issues: tuple[str, ...]

    @property
    def tz(self) -> tzinfo:
        """The programme's timezone: the UTC offset of "now" (IST has no daylight saving)."""
        tz = self.now.tzinfo
        assert tz is not None, "load_dataset only accepts a 'now' with an offset"
        return tz

    def progress_for(self, student_id: str) -> list[ProgressEntry]:
        return [entry for entry in self.progress if entry.student_id == student_id]


def load_dataset(data_dir: Path) -> Dataset:
    """Read and clean every file in ``data_dir``. Raises ``DataError`` if it cannot."""
    return _Loader(data_dir).load()


class _Loader:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.issues: list[str] = []

    def load(self) -> Dataset:
        now = self._now()
        tz = now.tzinfo
        assert tz is not None
        students = self._students()
        parents = self._parents()
        coaches = self._coaches()
        self._check_links(students, parents, coaches)
        sessions = self._sessions(tz, students)
        roadmaps = self._roadmaps(students)
        progress = self._progress(students)
        faqs = self._faqs()
        return Dataset(
            now=now,
            students=students,
            parents=parents,
            coaches=coaches,
            sessions=sessions,
            roadmaps=roadmaps,
            progress=progress,
            faqs=faqs,
            issues=tuple(self.issues),
        )

    # -- files ---------------------------------------------------------------

    def _read(self, filename: str) -> Any:
        path = self.data_dir / filename
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise DataError(f"{path}: file not found") from None
        except json.JSONDecodeError as error:
            raise DataError(f"{path}: not valid JSON ({error})") from None

    def _rows(self, filename: str) -> list[Record]:
        rows = self._read(filename)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise DataError(f"{filename}: expected a list of objects")
        return rows

    def _now(self) -> datetime:
        meta = self._read("meta.json")
        if not isinstance(meta, dict):
            raise DataError("meta.json: expected an object")
        raw = _text(meta, "now", "meta.json")
        try:
            now = datetime.fromisoformat(raw)
        except ValueError:
            raise DataError(f"meta.json: 'now' is not an ISO 8601 timestamp: {raw!r}") from None
        if now.tzinfo is None:
            raise DataError("meta.json: 'now' needs a UTC offset, e.g. +05:30")
        return now

    # -- people --------------------------------------------------------------

    def _students(self) -> dict[str, Student]:
        students = {}
        for row in self._unique("students.json", "student_id", "student"):
            where = f"student {row['student_id']}"
            student_id = self._id(_text(row, "student_id", where), where)
            students[student_id] = Student(
                student_id=student_id,
                name=self._name(_text(row, "name", where), where),
                grade=_int(row, "grade", where),
                coach_id=self._id(_text(row, "coach_id", where), where),
                parent_ids=self._ids(row, "parent_ids", where),
                status=_text(row, "status", where).strip().lower(),
                joined_on=self._date(_text(row, "joined_on", where), where),
            )
        return students

    def _parents(self) -> dict[str, Parent]:
        parents = {}
        for row in self._unique("parents.json", "parent_id", "parent"):
            where = f"parent {row['parent_id']}"
            parent_id = self._id(_text(row, "parent_id", where), where)
            parents[parent_id] = Parent(parent_id, self._ids(row, "student_ids", where))
        return parents

    def _coaches(self) -> dict[str, Coach]:
        coaches = {}
        for row in self._unique("coaches.json", "coach_id", "coach"):
            where = f"coach {row['coach_id']}"
            coach_id = self._id(_text(row, "coach_id", where), where)
            coaches[coach_id] = Coach(coach_id, self._ids(row, "student_ids", where))
        return coaches

    def _check_links(
        self,
        students: Mapping[str, Student],
        parents: Mapping[str, Parent],
        coaches: Mapping[str, Coach],
    ) -> None:
        """Every student needs a real coach. A parent or coach link stated on one side only
        is reported here, and access.py grants nothing for it: the two records disagree."""
        for student in students.values():
            if student.coach_id not in coaches:
                raise DataError(
                    f"student {student.student_id}: coach {student.coach_id} does not exist, "
                    "so escalations would have nowhere to go"
                )
            for parent_id in sorted(student.parent_ids):
                parent = parents.get(parent_id)
                if parent is None or student.student_id not in parent.student_ids:
                    self.issues.append(
                        f"student {student.student_id} lists parent {parent_id}, but that parent "
                        "does not list the student; the link is ignored"
                    )
        for parent in parents.values():
            for student_id in sorted(parent.student_ids):
                linked = students.get(student_id)
                if linked is None or parent.parent_id not in linked.parent_ids:
                    self.issues.append(
                        f"parent {parent.parent_id} lists student {student_id}, but the student "
                        "does not list that parent; the link is ignored"
                    )
        for coach in coaches.values():
            for student_id in sorted(coach.student_ids):
                linked = students.get(student_id)
                if linked is None or linked.coach_id != coach.coach_id:
                    self.issues.append(
                        f"coach {coach.coach_id} lists student {student_id}, but the student "
                        "has a different coach; the link is ignored"
                    )

    # -- sessions, roadmaps, progress ---------------------------------------

    def _sessions(self, tz: tzinfo, students: Mapping[str, Student]) -> dict[str, Session]:
        sessions = {}
        for row in self._unique("sessions.json", "session_id", "session"):
            where = f"session {row['session_id']}"
            session_id = self._id(_text(row, "session_id", where), where)
            raw_start = _text(row, "start", where)
            try:
                parsed = parse_instant(raw_start, tz)
            except ValueError:
                raise DataError(f"{where}: unreadable start time {raw_start!r}") from None
            if parsed.utcoffset() != tz.utcoffset(None):
                self.issues.append(
                    f"{where}: start {raw_start!r} is not in IST; in IST it is "
                    f"{format_instant(parsed, tz)}"
                )
            start = parsed.astimezone(tz)
            duration = _int(row, "duration_min", where)
            if duration <= 0:
                raise DataError(f"{where}: duration_min must be positive, got {duration}")
            student_id = self._id(_text(row, "student_id", where), where)
            if student_id not in students:
                self.issues.append(f"{where}: unknown student {student_id}; nobody can see it")
            sessions[session_id] = Session(
                session_id=session_id,
                student_id=student_id,
                mentor_id=self._id(_text(row, "mentor_id", where), where),
                mentor_name=self._name(_text(row, "mentor_name", where), where),
                type=_text(row, "type", where).strip(),
                start=start,
                duration_min=duration,
                status=_text(row, "status", where).strip().lower(),
                summary=_optional_text(row, "summary_for_family", where),
            )
        return sessions

    def _roadmaps(self, students: Mapping[str, Student]) -> dict[str, Roadmap]:
        roadmaps = {}
        for row in self._unique("roadmaps.json", "student_id", "roadmap"):
            where = f"roadmap {row['student_id']}"
            student_id = self._id(_text(row, "student_id", where), where)
            roadmaps[student_id] = Roadmap(
                student_id=student_id,
                updated_at=self._date(_text(row, "updated_at", where), where),
                goals=tuple(self._goal(goal, where) for goal in _object_list(row, "goals", where)),
            )
        for student_id in sorted(set(students) - set(roadmaps)):
            self.issues.append(f"student {student_id} has no roadmap yet")
        return roadmaps

    def _goal(self, row: Record, where: str) -> Goal:
        where = f"{where} goal {row.get('goal_id')}"
        milestones = []
        for item in _object_list(row, "milestones", where):
            item_where = f"{where} milestone {item.get('milestone_id')}"
            milestones.append(
                Milestone(
                    milestone_id=_text(item, "milestone_id", item_where).strip(),
                    title=_text(item, "title", item_where).strip(),
                    status=_text(item, "status", item_where).strip().lower(),
                    due_date=self._date(_text(item, "due_date", item_where), item_where),
                )
            )
        return Goal(
            goal_id=_text(row, "goal_id", where).strip(),
            title=_text(row, "title", where).strip(),
            milestones=tuple(milestones),
        )

    def _progress(self, students: Mapping[str, Student]) -> tuple[ProgressEntry, ...]:
        entries = []
        for row in self._unique("progress_logs.json", "log_id", "progress log"):
            where = f"progress log {row['log_id']}"
            student_id = self._id(_text(row, "student_id", where), where)
            if student_id not in students:
                self.issues.append(f"{where}: unknown student {student_id}; nobody can see it")
            entries.append(
                ProgressEntry(
                    log_id=self._id(_text(row, "log_id", where), where),
                    student_id=student_id,
                    logged_on=self._date(_text(row, "date", where), where),
                    text=_text(row, "text", where).strip(),
                )
            )
        return tuple(sorted(entries, key=lambda entry: (entry.logged_on, entry.log_id)))

    # -- FAQs ----------------------------------------------------------------

    def _faqs(self) -> tuple[Faq, ...]:
        newest: dict[str, Faq] = {}
        for row in self._unique("faqs.json", "faq_id", "FAQ"):
            where = f"FAQ {row['faq_id']}"
            faq = Faq(
                faq_id=self._id(_text(row, "faq_id", where), where),
                question=_text(row, "question", where).strip(),
                answer=_text(row, "answer", where).strip(),
                updated_at=self._date(_text(row, "updated_at", where), where),
                audience=_text(row, "audience", where).strip().lower(),
            )
            if faq.audience not in {"all", "internal"}:
                self.issues.append(f"{where}: unknown audience {faq.audience!r}; shown to nobody")
            # The same question answered twice means the policy changed: keep the newest
            # answer. On a tie the higher ID wins, assuming IDs are handed out in order.
            key = _question_key(faq.question)
            current = newest.get(key)
            if current is None:
                newest[key] = faq
                continue
            old, new = sorted((current, faq), key=lambda f: (f.updated_at, f.faq_id))
            newest[key] = new
            self.issues.append(
                f"FAQ {old.faq_id} ({old.updated_at}) is superseded by {new.faq_id} "
                f"({new.updated_at}); only {new.faq_id} is searchable"
            )
        return tuple(sorted(newest.values(), key=lambda f: f.faq_id))

    # -- cleaning helpers ----------------------------------------------------

    def _unique(self, filename: str, key: str, kind: str) -> list[Record]:
        """Collapse exact duplicates; refuse conflicting ones (we cannot know which is right)."""
        kept: dict[str, Record] = {}
        for row in self._rows(filename):
            record_id = _text(row, key, f"{filename} row").strip().upper()
            if record_id in kept:
                if kept[record_id] != row:
                    raise DataError(
                        f"{kind} {record_id} appears twice with different contents; "
                        "refusing to guess which copy is right"
                    )
                self.issues.append(f"{kind} {record_id} appears twice (identical); kept one copy")
                continue
            kept[record_id] = row
        return list(kept.values())

    def _id(self, raw: str, where: str) -> str:
        cleaned = raw.strip().upper()
        if cleaned != raw:
            self.issues.append(f"{where}: ID {raw!r} read as {cleaned!r}")
        return cleaned

    def _ids(self, row: Record, key: str, where: str) -> frozenset[str]:
        return frozenset(self._id(raw, where) for raw in _text_list(row, key, where))

    def _name(self, raw: str, where: str) -> str:
        name = " ".join(raw.split())
        if name.islower() or name.isupper():
            name = " ".join(word[:1].upper() + word[1:].lower() for word in name.split())
        if name != raw:
            self.issues.append(f"{where}: name {raw!r} read as {name!r}")
        return name

    def _date(self, raw: str, where: str) -> date:
        try:
            parsed, reformatted = parse_record_date(raw.strip())
        except ValueError:
            raise DataError(f"{where}: unreadable date {raw!r}") from None
        if reformatted:
            self.issues.append(f"{where}: date {raw!r} read as {parsed.isoformat()} (day first)")
        return parsed


# -- typed field access -------------------------------------------------------


def _field(row: Record, key: str, where: str) -> Any:
    try:
        return row[key]
    except KeyError:
        raise DataError(f"{where}: missing field '{key}'") from None


def _text(row: Record, key: str, where: str) -> str:
    value = _field(row, key, where)
    if not isinstance(value, str):
        raise DataError(f"{where}: '{key}' should be text, got {value!r}")
    return value


def _int(row: Record, key: str, where: str) -> int:
    value = _field(row, key, where)
    if not isinstance(value, int) or isinstance(value, bool):
        raise DataError(f"{where}: '{key}' should be a whole number, got {value!r}")
    return value


def _optional_text(row: Record, key: str, where: str) -> str | None:
    value = row.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise DataError(f"{where}: '{key}' should be text or null, got {value!r}")
    return value.strip() or None


def _list_of(row: Record, key: str, where: str, check: Callable[[Any], bool]) -> list[Any]:
    value = _field(row, key, where)
    if not isinstance(value, list) or not all(check(item) for item in value):
        raise DataError(f"{where}: '{key}' has an unexpected shape")
    return value


def _text_list(row: Record, key: str, where: str) -> list[str]:
    return _list_of(row, key, where, lambda item: isinstance(item, str))


def _object_list(row: Record, key: str, where: str) -> list[Record]:
    return _list_of(row, key, where, lambda item: isinstance(item, dict))


def _question_key(question: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", question.lower()))
