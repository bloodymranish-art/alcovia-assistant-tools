"""Argument checking and date/time parsing, in isolation."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import pytest

from assistant_tools.errors import ErrorCode, ToolError
from assistant_tools.schema import validate_args
from assistant_tools.timeutil import (
    format_instant,
    parse_date_arg,
    parse_datetime_arg,
    parse_record_date,
)

IST = timezone(timedelta(hours=5, minutes=30))
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "student_id": {"type": "string", "maxLength": 5, "description": "Who."},
        "status": {"type": "string", "enum": ["upcoming", "past"], "description": "Which."},
        "text": {"type": "string", "description": "What was said."},
    },
    "required": ["text"],
    "additionalProperties": False,
}


def _code(error: pytest.ExceptionInfo[ToolError]) -> ErrorCode:
    return error.value.code


def test_strings_are_trimmed_and_blank_optionals_dropped() -> None:
    args = validate_args(SCHEMA, {"student_id": "  ST001 ", "status": "  ", "text": " hi "})
    assert args == {"student_id": "ST001", "text": "hi"}


def test_null_optional_is_the_same_as_leaving_it_out() -> None:
    assert validate_args(SCHEMA, {"status": None, "text": "hi"}) == {"text": "hi"}


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        ({}, "'text' is required: What was said."),
        ({"text": "   "}, "'text' is required"),
        ({"text": 5}, "'text' must be a string, got int"),
        ({"text": "hi", "status": "soon"}, "must be one of upcoming, past"),
        ({"text": "hi", "student_id": "ST0001"}, "at most 5 characters"),
        ({"text": "hi", "limit": 5, "caller_id": "P1"}, "Unknown argument(s): caller_id, limit"),
    ],
)
def test_bad_arguments_are_explained(args: dict[str, Any], fragment: str) -> None:
    with pytest.raises(ToolError) as error:
        validate_args(SCHEMA, args)
    assert _code(error) == ErrorCode.INVALID_REQUEST
    assert fragment in error.value.message


@pytest.mark.parametrize("args", [["text"], "text", 3])
def test_args_must_be_an_object(args: Any) -> None:
    with pytest.raises(ToolError, match="'args' must be a JSON object"):
        validate_args(SCHEMA, args)


def test_missing_args_means_no_arguments() -> None:
    no_required = {**SCHEMA, "required": []}
    assert validate_args(no_required, None) == {}


def test_schema_types_other_than_string_are_a_programming_error() -> None:
    """Every argument of every tool is a string; a new type must be implemented first."""
    schema = {**SCHEMA, "properties": {"n": {"type": "integer"}}, "required": []}
    with pytest.raises(NotImplementedError):
        validate_args(schema, {"n": 1})


def test_record_dates_accept_iso_and_day_first_slashes() -> None:
    assert parse_record_date("2026-12-17") == (date(2026, 12, 17), False)
    assert parse_record_date("17/12/2026") == (date(2026, 12, 17), True)
    assert parse_record_date("7/2/2026") == (date(2026, 2, 7), True)
    for bad in ("12-17-2026", "2026/12/17", "31/02/2026"):
        with pytest.raises(ValueError):  # noqa: PT011 (the message is not the point)
            parse_record_date(bad)


def test_date_argument_must_be_iso() -> None:
    assert parse_date_arg("from", "2026-11-01") == date(2026, 11, 1)
    with pytest.raises(ToolError, match="YYYY-MM-DD"):
        parse_date_arg("from", "01-11-2026")


def test_datetime_argument_offsets() -> None:
    assert parse_datetime_arg("t", "2026-12-28T17:30:00+05:30", IST).isoformat() == (
        "2026-12-28T17:30:00+05:30"
    )
    assert parse_datetime_arg("t", "2026-12-28T12:00:00Z", IST) == datetime(
        2026, 12, 28, 17, 30, tzinfo=IST
    )
    assert parse_datetime_arg("t", "2026-12-28T17:30", IST).utcoffset() == timedelta(hours=5.5)


def test_bare_date_asks_for_a_time_and_garbage_is_invalid() -> None:
    with pytest.raises(ToolError) as error:
        parse_datetime_arg("new_datetime", "2026-12-28", IST)
    assert _code(error) == ErrorCode.NEEDS_CLARIFICATION
    with pytest.raises(ToolError) as error:
        parse_datetime_arg("new_datetime", "tomorrow at 5", IST)
    assert _code(error) == ErrorCode.INVALID_REQUEST


def test_instants_are_always_shown_in_ist_without_fractions() -> None:
    utc = datetime(2026, 12, 21, 6, 0, 0, 123456, tzinfo=UTC)
    assert format_instant(utc, IST) == "2026-12-21T11:30:00+05:30"
