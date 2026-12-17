"""The eight tools: what each one is for (written for the model), its argument schema,
and its handler.

A handler reads like the rule it implements. Each one resolves who and what the call
is about through ``access`` (which refuses anything the caller may not touch), checks
``policy`` before an action, and builds its answer with ``views``, so no handler can
leak a field or skip a check on its own.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, tzinfo
from typing import Any

from . import access, caveats, faq_search, policy, views
from .access import Caller
from .dataset import Dataset
from .errors import invalid, not_found
from .state import State
from .timeutil import format_instant, parse_date_arg, parse_datetime_arg

Json = dict[str, Any]


@dataclass(frozen=True)
class ToolContext:
    state: State
    caller: Caller

    @property
    def dataset(self) -> Dataset:
        return self.state.dataset

    @property
    def now(self) -> datetime:
        return self.state.dataset.now

    @property
    def tz(self) -> tzinfo:
        return self.state.dataset.tz


Handler = Callable[[ToolContext, dict[str, str]], Json]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    handler: Handler
    uses_clock: bool = False  # its description should tell the model what "now" is


# -- argument schemas ---------------------------------------------------------

_STUDENT_ID = {
    "type": "string",
    "maxLength": 20,
    "description": (
        "The student's ID, e.g. 'ST012', from list_students. Leave it out only when the user "
        "can act for exactly one student (a teen, or a parent with one child); otherwise "
        "leaving it out returns needs_clarification."
    ),
}


def _schema(properties: Mapping[str, Any], required: tuple[str, ...] = ()) -> Json:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(required),
        "additionalProperties": False,
    }


# -- read tools ---------------------------------------------------------------


def list_students(ctx: ToolContext, args: dict[str, str]) -> Json:
    students = access.students_for(ctx.dataset, ctx.caller)
    if "name" in args:
        wanted = _words(args["name"])
        if not wanted:
            raise invalid("'name' must contain letters, e.g. 'aarav'.")
        students = [s for s in students if _name_matches(_words(s.name), wanted)]
    return {"students": [views.student(s) for s in students]}


def _words(text: str) -> list[str]:
    """Lower-case words with punctuation removed: "D'Souza" -> ["dsouza"]."""
    return re.sub(r"[^\w\s-]", "", text.lower()).replace("-", " ").split()


def _name_matches(name_words: list[str], wanted: list[str]) -> bool:
    """Every word typed must start a word of the name: "aar" and "khanna" both match
    "Aarav Khanna", "rav" does not. A typo matches nothing; we never guess."""
    return all(any(word.startswith(part) for word in name_words) for part in wanted)


def get_roadmap(ctx: ToolContext, args: dict[str, str]) -> Json:
    student = access.resolve_student(ctx.dataset, ctx.caller, args.get("student_id"))
    roadmap = ctx.dataset.roadmaps.get(student.student_id)
    if roadmap is None:
        raise not_found(
            f"{student.name} ({student.student_id}) has no roadmap yet; they joined on "
            f"{student.joined_on.isoformat()}. Tell the user it has not been set up, and do not "
            "describe one."
        )
    warnings = caveats.milestone_warnings(roadmap, ctx.dataset.progress_for(student.student_id))
    return views.roadmap(roadmap, warnings)


def list_sessions(ctx: ToolContext, args: dict[str, str]) -> Json:
    student = access.resolve_student(ctx.dataset, ctx.caller, args.get("student_id"))
    sessions = sorted(
        (s for s in ctx.state.sessions.values() if s.student_id == student.student_id),
        key=lambda s: (s.start, s.session_id),
    )
    # Upcoming and past are decided by the clock, not by the status field: S006 still
    # says "scheduled" a week after it happened, and S007 is stored in UTC.
    status = args.get("status")
    if status == "upcoming":
        sessions = [s for s in sessions if s.status == "scheduled" and s.start > ctx.now]
    elif status == "past":
        sessions = [s for s in sessions if s.start <= ctx.now]
    return {
        "sessions": [
            views.session(s, ctx.tz, caveats.session_warnings(s, ctx.now, ctx.tz)) for s in sessions
        ]
    }


def get_progress(ctx: ToolContext, args: dict[str, str]) -> Json:
    student = access.resolve_student(ctx.dataset, ctx.caller, args.get("student_id"))
    first = parse_date_arg("from", args["from"]) if "from" in args else None
    last = parse_date_arg("to", args["to"]) if "to" in args else None
    if first and last and first > last:
        raise invalid(f"'from' ({first}) is after 'to' ({last}); swap them or fix the range.")
    entries = [
        entry
        for entry in ctx.dataset.progress_for(student.student_id)
        if (first is None or entry.logged_on >= first) and (last is None or entry.logged_on <= last)
    ]
    return {"entries": [views.progress_entry(entry) for entry in entries]}


def search_faqs(ctx: ToolContext, args: dict[str, str]) -> Json:
    visible = [faq for faq in ctx.dataset.faqs if access.can_see_faq(ctx.caller, faq)]
    return {"results": [views.faq(faq) for faq in faq_search.search(visible, args["query"])]}


# -- action tools -------------------------------------------------------------


def reschedule_session(ctx: ToolContext, args: dict[str, str]) -> Json:
    session = access.resolve_session(
        ctx.dataset, ctx.state.sessions, ctx.caller, args["session_id"]
    )
    new_start = parse_datetime_arg("new_datetime", args["new_datetime"], ctx.tz)
    policy.check_reschedule(
        session,
        new_start,
        now=ctx.now,
        tz=ctx.tz,
        sessions=ctx.state.sessions.values(),
        reschedules_this_month=ctx.state.count("reschedule_session", session.student_id, ctx.now),
    )
    moved = replace(session, start=new_start.astimezone(ctx.tz))
    warnings = caveats.session_warnings(moved, ctx.now, ctx.tz)
    result = {"session": views.session(moved, ctx.tz, warnings)}
    _record(
        ctx,
        "reschedule_session",
        session.student_id,
        args,
        result,
        previous_start=format_instant(session.start, ctx.tz),
    )
    return result


def escalate_to_coach(ctx: ToolContext, args: dict[str, str]) -> Json:
    student = access.resolve_student(ctx.dataset, ctx.caller, args.get("student_id"))
    task = {
        "task_id": ctx.state.next_id("escalate_to_coach", "T"),
        "student_id": student.student_id,
        "coach_id": student.coach_id,
        "reason": args["reason"],
    }
    result = {"task": task}
    _record(ctx, "escalate_to_coach", student.student_id, args, result)
    return result


def log_feedback(ctx: ToolContext, args: dict[str, str]) -> Json:
    student = access.resolve_student(ctx.dataset, ctx.caller, args.get("student_id"))
    result = {
        "feedback": {
            "feedback_id": ctx.state.next_id("log_feedback", "FB"),
            "student_id": student.student_id,
        }
    }
    _record(ctx, "log_feedback", student.student_id, args, result)
    return result


def _record(
    ctx: ToolContext, tool: str, student_id: str, args: dict[str, str], result: Json, **extra: str
) -> None:
    ctx.state.record(
        {
            "seq": len(ctx.state.log.entries) + 1,
            "at": format_instant(ctx.now, ctx.tz),
            "tool": tool,
            "caller_id": ctx.caller.caller_id,
            "role": ctx.caller.role,
            "student_id": student_id,
            "args": args,
            "result": result,
            **extra,
        }
    )


# -- the registry: what GET /tools publishes ----------------------------------

TOOLS: tuple[Tool, ...] = (
    Tool(
        name="list_students",
        description=(
            "List the students the current user can act for: a teen gets only themselves, a "
            "parent their linked children, a coach their assigned students. Call it first to "
            "turn a name the user mentions into a student_id, or to see which children a "
            "parent has. Each student has student_id, name, grade, coach_id and status "
            "('active' or 'paused'). If several students match a name, ask the user which one "
            "they mean. An empty list means nobody by that name is linked to this user: say "
            "so, and never guess an ID instead."
        ),
        input_schema=_schema(
            {
                "name": {
                    "type": "string",
                    "maxLength": 100,
                    "description": (
                        "Optional. Part of the student's name in any case, e.g. 'aarav' or "
                        "'Aarav K'. Each word must match the start of a word in the name."
                    ),
                }
            }
        ),
        handler=list_students,
    ),
    Tool(
        name="get_roadmap",
        description=(
            "Get a student's roadmap: goals, each with milestones (milestone_id, title, status "
            "'not_started' | 'in_progress' | 'done', due_date YYYY-MM-DD), and updated_at, the "
            "date the roadmap was last updated. Use it for 'what's left on the roadmap?' or "
            "'is the prototype done?'. A milestone may carry 'warnings' when newer information "
            "contradicts its status: tell the user about the conflict instead of stating the "
            "status as fact. Errors: not_found if the student has no roadmap yet (say so; do "
            "not invent one); forbidden if the user may not see this student."
        ),
        input_schema=_schema({"student_id": _STUDENT_ID}),
        handler=get_roadmap,
    ),
    Tool(
        name="list_sessions",
        description=(
            "List a student's mentor sessions, earliest first, with start times in IST "
            "(+05:30). status='upcoming': still scheduled and starting after now; use it for "
            "'when is my next session?'. status='past': the start time has passed, whatever "
            "happened. Leave status out for every session, including cancelled ones. Each "
            "session has session_id, type, mentor_name, start, duration_min, status "
            "('scheduled' | 'completed' | 'cancelled') and summary (the mentor's note for the "
            "family, or null). A session may carry 'warnings' (for example it falls in the "
            "winter break, or it was never closed after its time passed): pass them on rather "
            "than presenting the session as certain."
        ),
        input_schema=_schema(
            {
                "student_id": _STUDENT_ID,
                "status": {
                    "type": "string",
                    "enum": ["upcoming", "past"],
                    "description": "Optional: 'upcoming' or 'past'. Leave out for all sessions.",
                },
            }
        ),
        handler=list_sessions,
        uses_clock=True,
    ),
    Tool(
        name="get_progress",
        description=(
            "Get the dated progress notes the coach logged for a student (log_id, date, text), "
            "earliest first. Use it for 'how is my child doing?' or 'what happened last "
            "month?'. 'from' and 'to' are optional and inclusive. An empty list means nothing "
            "was logged in that range, not that nothing happened. Errors: invalid_request if a "
            "date is not YYYY-MM-DD or 'from' is after 'to'."
        ),
        input_schema=_schema(
            {
                "student_id": _STUDENT_ID,
                "from": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional first day to include, YYYY-MM-DD.",
                },
                "to": {
                    "type": "string",
                    "format": "date",
                    "description": "Optional last day to include, YYYY-MM-DD.",
                },
            }
        ),
        handler=get_progress,
        uses_clock=True,
    ),
    Tool(
        name="search_faqs",
        description=(
            "Search the programme FAQ for policies and how-tos: rescheduling rules, refunds, "
            "payments and discounts, session length, workshops, breaks, pausing, support "
            "hours, privacy. Pass the user's question in plain words. Returns up to 3 entries "
            "(faq_id, question, answer, updated_at), best match first; only the current "
            "version of each policy is returned. An empty list means the FAQ does not answer "
            "the question: say you don't know and suggest asking the coach. Never answer a "
            "policy question from general knowledge."
        ),
        input_schema=_schema(
            {
                "query": {
                    "type": "string",
                    "maxLength": 300,
                    "description": (
                        "The user's question in plain words, e.g. 'how long is a mentor session'."
                    ),
                }
            },
            required=("query",),
        ),
        handler=search_faqs,
    ),
    Tool(
        name="reschedule_session",
        description=(
            "Move one upcoming session to a new start time. This changes a real family's week: "
            "call it only after the user has confirmed which session and the exact new date "
            "and time. It is refused (invalid_request, with the reason) if the session is not "
            "scheduled or starts in less than 12 hours; if the new time is less than 12 hours "
            "away, more than 90 days away, in the winter break (30 December to 3 January), or "
            "overlaps another session of the student or the mentor; or if the student has "
            "already rescheduled 3 sessions this calendar month. Returns the updated session. "
            "After a refusal, explain the reason and ask the user for another time; never pick "
            "one yourself. Errors: needs_clarification if new_datetime has no time of day; "
            "not_found for an unknown session_id; forbidden if the session belongs to a student "
            "the user may not act for."
        ),
        input_schema=_schema(
            {
                "session_id": {
                    "type": "string",
                    "maxLength": 20,
                    "description": "The session's ID, e.g. 'S005', from list_sessions.",
                },
                "new_datetime": {
                    "type": "string",
                    "format": "date-time",
                    "maxLength": 40,
                    "description": (
                        "The new start time the user confirmed, ISO 8601 with a UTC offset, "
                        "e.g. '2026-12-28T17:30:00+05:30'. A time without an offset is read "
                        "as IST."
                    ),
                },
            },
            required=("session_id", "new_datetime"),
        ),
        handler=reschedule_session,
        uses_clock=True,
    ),
    Tool(
        name="escalate_to_coach",
        description=(
            "Create a task for the student's coach when a person needs to step in: a request "
            "to change mentor, a worry about the student's wellbeing or progress, a complaint "
            "that needs action, or anything the other tools cannot do (cancelling a session, "
            "refunds, pausing the programme, a session less than 12 hours away). The task goes "
            "to the coach assigned to the student; nothing is sent to anyone else. Returns "
            "task_id, student_id, coach_id and reason. Tell the user the coach will follow up, "
            "without promising a time."
        ),
        input_schema=_schema(
            {
                "student_id": _STUDENT_ID,
                "reason": {
                    "type": "string",
                    "maxLength": 50,
                    "description": (
                        "A short label for the kind of issue, e.g. 'mentor_change', "
                        "'schedule_problem', 'wellbeing_concern', 'progress_concern', "
                        "'complaint', 'billing' or 'other'."
                    ),
                },
                "summary": {
                    "type": "string",
                    "maxLength": 2000,
                    "description": (
                        "What the user needs, in a few sentences the coach can act on without "
                        "asking again. Include only what the user said about this student."
                    ),
                },
            },
            required=("reason", "summary"),
        ),
        handler=escalate_to_coach,
    ),
    Tool(
        name="log_feedback",
        description=(
            "Record feedback or a complaint about the programme (a session, a mentor, a "
            "workshop, the app) for a student. It is stored for the team to review and nobody "
            "is notified, so if the user needs a reply or an action, also use "
            "escalate_to_coach. Returns feedback_id and student_id."
        ),
        input_schema=_schema(
            {
                "student_id": _STUDENT_ID,
                "text": {
                    "type": "string",
                    "maxLength": 2000,
                    "description": "The feedback, in the user's own words.",
                },
            },
            required=("text",),
        ),
        handler=log_feedback,
    ),
)

TOOLS_BY_NAME: Mapping[str, Tool] = {tool.name: tool for tool in TOOLS}
