"""Who may see and do what. Every privacy rule in the service lives in this module.

- A teen acts only for themselves.
- A parent acts for a child only when the parent record and the student record both
  state the link. If the two records disagree, no access is granted.
- A coach acts for a student only when the coach record lists the student and the
  student record names that coach.
- Internal FAQ entries are for coaches (staff) only; teens and parents never see them.

The model calling the tools can be tricked into asking for anything, so the caller's
identity comes from the app (``caller_id`` and ``role``), never from tool arguments.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .dataset import Dataset, Faq, Session, Student
from .errors import clarify, forbidden, not_found

ROLES = ("teen", "parent", "coach")


@dataclass(frozen=True)
class Caller:
    caller_id: str
    role: str


def authenticate(dataset: Dataset, caller_id: str, role: str) -> Caller:
    """Check that the identity sent by the app is a real person with that role."""
    if role not in ROLES:
        raise forbidden(
            f"Unknown role {role!r}. The assistant acts only for a teen, parent or coach."
        )
    people = {"teen": dataset.students, "parent": dataset.parents, "coach": dataset.coaches}[role]
    if caller_id not in people:
        raise forbidden(f"{caller_id!r} is not a known {role}, so no tool can be used for them.")
    return Caller(caller_id=caller_id, role=role)


def can_act_for(dataset: Dataset, caller: Caller, student_id: str) -> bool:
    student = dataset.students.get(student_id)
    if student is None:
        return False
    if caller.role == "teen":
        return caller.caller_id == student_id
    if caller.role == "parent":
        parent = dataset.parents.get(caller.caller_id)
        return (
            parent is not None
            and student_id in parent.student_ids
            and caller.caller_id in student.parent_ids
        )
    if caller.role == "coach":
        coach = dataset.coaches.get(caller.caller_id)
        return (
            coach is not None
            and student_id in coach.student_ids
            and student.coach_id == caller.caller_id
        )
    return False


def students_for(dataset: Dataset, caller: Caller) -> list[Student]:
    """The students this caller can act for, in ID order."""
    return [
        student
        for student_id, student in sorted(dataset.students.items())
        if can_act_for(dataset, caller, student_id)
    ]


def resolve_student(dataset: Dataset, caller: Caller, student_id: str | None) -> Student:
    """Return the student a tool call is about, or refuse.

    ``student_id`` may be left out when the caller can act for exactly one student
    (a teen, or a parent with one child): there is nothing to guess. With several
    candidates the user has to say which one, so the model is asked to clarify.
    """
    if student_id is None:
        candidates = students_for(dataset, caller)
        if len(candidates) == 1:
            return candidates[0]
        if not candidates:
            raise forbidden("This user is not linked to any student.")
        names = ", ".join(f"{s.name} ({s.student_id})" for s in candidates)
        raise clarify(
            f"This user can act for several students: {names}. Ask the user which one they "
            "mean, then pass its student_id."
        )
    if student_id not in dataset.students:
        raise not_found(
            f"There is no student with ID {student_id!r}. Use list_students to find valid IDs."
        )
    if not can_act_for(dataset, caller, student_id):
        raise forbidden(
            f"This user may not see or act for student {student_id}. Do not retry with other "
            "IDs; tell the user you can only help with their own students."
        )
    return dataset.students[student_id]


def resolve_session(
    dataset: Dataset, sessions: Mapping[str, Session], caller: Caller, session_id: str
) -> Session:
    """Return a session the caller may act on, or refuse."""
    session = sessions.get(session_id)
    if session is None:
        raise not_found(
            f"There is no session with ID {session_id!r}. Use list_sessions to find valid IDs."
        )
    if not can_act_for(dataset, caller, session.student_id):
        raise forbidden(
            f"Session {session_id} belongs to a student this user may not act for. Do not "
            "retry with other IDs."
        )
    return session


def can_see_faq(caller: Caller, faq: Faq) -> bool:
    if faq.audience == "all":
        return True
    if faq.audience == "internal":
        return caller.role == "coach"
    return False  # unknown audience: fail closed
