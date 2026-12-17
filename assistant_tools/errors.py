"""The four error codes a tool can return, and the exception that carries them.

How the codes are chosen, everywhere in the service:

- ``forbidden``: the problem is *who* is asking. The caller is unknown, or may not
  act for that student or session. Someone else could make the same call.
- ``not_found``: there is no record with that ID (or the student has no roadmap yet).
- ``invalid_request``: the problem is *what* is asked. An argument is missing or
  malformed, or the action breaks a programme rule, so nobody could make the call.
- ``needs_clarification``: the request is ambiguous and only the user can settle it
  (which child? what time of day?).
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    INVALID_REQUEST = "invalid_request"
    NEEDS_CLARIFICATION = "needs_clarification"


class ToolError(Exception):
    """A refusal the model should read: an error code plus a plain-language reason."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def forbidden(message: str) -> ToolError:
    return ToolError(ErrorCode.FORBIDDEN, message)


def not_found(message: str) -> ToolError:
    return ToolError(ErrorCode.NOT_FOUND, message)


def invalid(message: str) -> ToolError:
    return ToolError(ErrorCode.INVALID_REQUEST, message)


def clarify(message: str) -> ToolError:
    return ToolError(ErrorCode.NEEDS_CLARIFICATION, message)
