"""Warnings attached to records the data does not fully support.

The rule is "no wrong answers presented as right". When the data contradicts itself,
the tools return the record as stored *plus* a ``warnings`` list in plain words, so
the model tells the user about the doubt instead of stating a guess as fact. Records
without problems get no ``warnings`` key, so their shape matches sample_calls.json.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, tzinfo

from .dataset import ProgressEntry, Roadmap, Session
from .policy import overlaps_winter_break


def session_warnings(session: Session, now: datetime, tz: tzinfo) -> list[str]:
    warnings = []
    if session.status == "scheduled" and session.end <= now:
        # S006: it ended days ago but nobody closed the record.
        warnings.append(
            "This session's time has passed but it is still marked 'scheduled': the record "
            "was never updated, so whether it took place is not confirmed."
        )
    if session.status == "scheduled" and overlaps_winter_break(session.start, session.end, tz):
        # S068: booked on 3 January, inside the break.
        warnings.append(
            "This session falls in the winter break (30 December to 3 January), when no "
            "sessions run (FAQ F016). Ask the coach to confirm it before relying on it."
        )
    return warnings


def milestone_warnings(roadmap: Roadmap, entries: Iterable[ProgressEntry]) -> dict[str, list[str]]:
    """Flag milestones that a progress note written after the roadmap's last update names.

    L057 (2026-12-18) says "'Build the first prototype' is still pending", while the
    roadmap, last updated 2026-12-01, marks that milestone done. The newer note may be
    right, so the status is shown with the note next to it rather than silently kept
    or silently changed.
    """
    newer = [entry for entry in entries if entry.logged_on > roadmap.updated_at]
    warnings: dict[str, list[str]] = {}
    for goal in roadmap.goals:
        for milestone in goal.milestones:
            title = milestone.title.casefold()
            for entry in newer:
                if title and title in entry.text.casefold():
                    warnings.setdefault(milestone.milestone_id, []).append(
                        f"A progress note from {entry.logged_on.isoformat()} ({entry.log_id}), "
                        f"newer than this roadmap (last updated "
                        f"{roadmap.updated_at.isoformat()}), says: {entry.text!r}. The status "
                        f"{milestone.status!r} may be out of date; do not present it as certain."
                    )
    return warnings
