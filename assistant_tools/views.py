"""What a caller is shown. The only code that turns records into response JSON.

Each view names its fields one by one, following the shapes in sample_calls.json.
Nothing is ever produced by dumping a record, so a field added to the data later
cannot reach a caller by accident.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import tzinfo
from typing import Any

from .dataset import Faq, Milestone, ProgressEntry, Roadmap, Session, Student
from .timeutil import format_instant

Json = dict[str, Any]


def student(record: Student) -> Json:
    return {
        "student_id": record.student_id,
        "name": record.name,
        "grade": record.grade,
        "coach_id": record.coach_id,
        "status": record.status,
    }


def session(record: Session, tz: tzinfo, warnings: list[str]) -> Json:
    view: Json = {
        "session_id": record.session_id,
        "student_id": record.student_id,
        "type": record.type,
        "mentor_name": record.mentor_name,
        "start": format_instant(record.start, tz),
        "duration_min": record.duration_min,
        "status": record.status,
        "summary": record.summary,
    }
    if warnings:
        view["warnings"] = warnings
    return view


def roadmap(record: Roadmap, warnings: Mapping[str, list[str]]) -> Json:
    return {
        "student_id": record.student_id,
        "updated_at": record.updated_at.isoformat(),
        "goals": [
            {
                "goal_id": goal.goal_id,
                "title": goal.title,
                "milestones": [
                    _milestone(item, warnings.get(item.milestone_id, []))
                    for item in goal.milestones
                ],
            }
            for goal in record.goals
        ],
    }


def _milestone(record: Milestone, warnings: list[str]) -> Json:
    view: Json = {
        "milestone_id": record.milestone_id,
        "title": record.title,
        "status": record.status,
        "due_date": record.due_date.isoformat(),
    }
    if warnings:
        view["warnings"] = warnings
    return view


def progress_entry(record: ProgressEntry) -> Json:
    return {
        "log_id": record.log_id,
        "student_id": record.student_id,
        "date": record.logged_on.isoformat(),
        "text": record.text,
    }


def faq(record: Faq) -> Json:
    return {
        "faq_id": record.faq_id,
        "question": record.question,
        "answer": record.answer,
        "updated_at": record.updated_at.isoformat(),
    }
