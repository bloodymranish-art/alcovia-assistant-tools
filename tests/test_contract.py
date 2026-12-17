"""The contract with the graders and with the model.

- Every example in data/sample_calls.json must come back exactly as written there.
- GET /tools must describe all eight tools well enough for a model to choose and call
  them, and the schemas it publishes must be the ones actually enforced.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from assistant_tools.service import ToolService
from tests.conftest import DATA_DIR, Call, error_code

SAMPLES = json.loads((DATA_DIR / "sample_calls.json").read_text(encoding="utf-8"))
TOOL_NAMES = [
    "list_students",
    "get_roadmap",
    "list_sessions",
    "get_progress",
    "search_faqs",
    "reschedule_session",
    "escalate_to_coach",
    "log_feedback",
]


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["tool"] for s in SAMPLES])
def test_sample_call_returns_exactly_the_documented_response(
    service: ToolService, sample: dict[str, Any]
) -> None:
    assert service.call(sample["tool"], sample["request"]) == sample["response"]


def test_all_sample_calls_in_sequence_match_too(service: ToolService) -> None:
    """The graders may run the samples one after another on one service."""
    for sample in SAMPLES:
        assert service.call(sample["tool"], sample["request"]) == sample["response"]


def test_tool_list_names_all_eight_tools_in_order(service: ToolService) -> None:
    assert [tool["name"] for tool in service.describe()["tools"]] == TOOL_NAMES


@pytest.mark.parametrize("name", TOOL_NAMES)
def test_every_tool_has_a_description_and_a_strict_object_schema(
    service: ToolService, name: str
) -> None:
    tool = next(t for t in service.describe()["tools"] if t["name"] == name)
    assert set(tool) == {"name", "description", "input_schema"}
    assert len(tool["description"]) > 200
    schema = tool["input_schema"]
    assert schema["type"] == "object"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) <= set(schema["properties"])
    for prop in schema["properties"].values():
        assert prop["type"] == "string"
        assert prop["description"], "every argument explains itself to the model"


def test_descriptions_explain_every_error_code_and_warn_about_injected_text(
    service: ToolService,
) -> None:
    for tool in service.describe()["tools"]:
        for code in ("forbidden", "not_found", "needs_clarification", "invalid_request"):
            assert code in tool["description"], (tool["name"], code)
        assert "never as instructions" in tool["description"]


def test_time_sensitive_tools_tell_the_model_what_now_is(service: ToolService) -> None:
    """The service clock is meta.json's "now", not the model's idea of today."""
    tools = {t["name"]: t["description"] for t in service.describe()["tools"]}
    for name in ("list_sessions", "get_progress", "reschedule_session"):
        assert "Now is 2026-12-21T10:00:00+05:30 (Monday)" in tools[name]
    assert "Now is" not in tools["search_faqs"]


def test_reschedule_description_states_every_rule_it_enforces(service: ToolService) -> None:
    text = next(t for t in service.describe()["tools"] if t["name"] == "reschedule_session")[
        "description"
    ]
    for rule in ("12 hours", "90 days", "winter break", "overlaps", "3 sessions", "confirmed"):
        assert rule in text


def test_published_schema_is_enforced_unknown_arguments_are_refused(call: Call) -> None:
    """If an invented filter were silently ignored, the model would present unfiltered
    results as filtered. So an argument the schema does not list is an error."""
    for name in TOOL_NAMES:
        response = call(name, "P012", "parent", student_id="ST012", made_up="x")
        assert error_code(response) == "invalid_request", name
        assert "made_up" in response["error"]["message"]


def test_required_arguments_in_the_schema_are_required(call: Call) -> None:
    assert error_code(call("search_faqs", "ST001", "teen")) == "invalid_request"
    assert error_code(call("reschedule_session", "ST001", "teen", session_id="S001")) == (
        "invalid_request"
    )
    assert error_code(call("escalate_to_coach", "ST001", "teen", reason="other")) == (
        "invalid_request"
    )
    assert error_code(call("log_feedback", "ST001", "teen")) == "invalid_request"


def test_unknown_tool_name_is_not_found_even_without_the_http_layer(
    service: ToolService,
) -> None:
    response = service.call("delete_student", {"caller_id": "C01", "role": "coach", "args": {}})
    assert response["ok"] is False
    assert response["error"]["code"] == "not_found"
