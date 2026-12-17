"""End to end over real HTTP, the way the graders' script will call the service."""

from __future__ import annotations

import http.client
import json
import socket
from typing import Any
from urllib.parse import urlsplit

import pytest

from assistant_tools.service import ToolService


def _request(
    base_url: str,
    method: str,
    path: str,
    body: Any = None,
    raw: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], http.client.HTTPResponse]:
    connection = http.client.HTTPConnection(urlsplit(base_url).netloc, timeout=10)
    payload = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    all_headers = {"Content-Type": "application/json", **(headers or {})}
    if payload is not None and "Content-Length" not in all_headers:
        all_headers["Content-Length"] = str(len(payload))
    connection.request(method, path, body=payload, headers=all_headers)
    response = connection.getresponse()
    data = json.loads(response.read().decode("utf-8"))
    connection.close()
    return response.status, data, response


def _tool(base_url: str, tool: str, caller_id: str, role: str, **args: Any) -> dict[str, Any]:
    status, data, _ = _request(
        base_url, "POST", f"/tools/{tool}", {"caller_id": caller_id, "role": role, "args": args}
    )
    assert status == 200
    return data


def test_tool_list_over_http(base_url: str) -> None:
    status, data, response = _request(base_url, "GET", "/tools")
    assert status == 200
    assert response.headers["Content-Type"] == "application/json; charset=utf-8"
    assert len(data["tools"]) == 8


def test_health(base_url: str) -> None:
    assert _request(base_url, "GET", "/health")[:2] == (200, {"ok": True, "data": {"status": "up"}})


def test_successful_and_refused_calls_are_both_http_200(base_url: str) -> None:
    """A refusal is an answer for the model, not a transport failure."""
    assert _tool(base_url, "list_students", "P001", "parent")["ok"] is True
    refused = _tool(base_url, "get_roadmap", "P001", "parent", student_id="ST002")
    assert refused["error"]["code"] == "forbidden"


def test_reschedule_list_reset_sequence(base_url: str) -> None:
    moved = _tool(
        base_url,
        "reschedule_session",
        "P014",
        "parent",
        session_id="S005",
        new_datetime="2026-12-28T17:30:00+05:30",
    )
    assert moved["ok"] is True
    upcoming = _tool(base_url, "list_sessions", "P014", "parent", status="upcoming")
    assert {s["session_id"]: s["start"] for s in upcoming["data"]["sessions"]}["S005"] == (
        "2026-12-28T17:30:00+05:30"
    )
    assert _request(base_url, "POST", "/reset")[:2] == (
        200,
        {"ok": True, "data": {"message": "Original dataset restored; action log cleared."}},
    )
    upcoming = _tool(base_url, "list_sessions", "P014", "parent", status="upcoming")
    assert {s["session_id"]: s["start"] for s in upcoming["data"]["sessions"]}["S005"] == (
        "2026-12-29T16:30:00+05:30"
    )


def test_unicode_survives_the_round_trip(base_url: str) -> None:
    found = _tool(base_url, "list_students", "C02", "coach", name="kiara d\u2019souza")
    assert found["data"]["students"][0]["name"] == "Kiara D'Souza"


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [
        ("POST", "/tools/delete_student", 404, "not_found"),
        ("GET", "/nowhere", 404, "not_found"),
        ("POST", "/nowhere", 404, "not_found"),
        ("GET", "/tools/list_students", 405, "invalid_request"),
        ("GET", "/reset", 405, "invalid_request"),
        ("POST", "/tools", 405, "invalid_request"),
        ("PUT", "/tools/list_students", 405, "invalid_request"),
        ("DELETE", "/tools", 405, "invalid_request"),
        ("PATCH", "/tools/list_students", 405, "invalid_request"),
        ("OPTIONS", "/tools", 405, "invalid_request"),
    ],
)
def test_routing_errors_use_the_same_envelope(
    base_url: str, method: str, path: str, status: int, code: str
) -> None:
    got_status, data, _ = _request(base_url, method, path, {"caller_id": "P001", "role": "parent"})
    assert got_status == status
    assert data["ok"] is False
    assert data["error"]["code"] == code


def test_body_that_is_not_json_is_a_400(base_url: str) -> None:
    status, data, _ = _request(base_url, "POST", "/tools/list_students", raw=b"{caller_id: P001")
    assert status == 400
    assert data["error"]["code"] == "invalid_request"


def test_empty_body_reaches_the_tool_and_is_refused_there(base_url: str) -> None:
    status, data, _ = _request(base_url, "POST", "/tools/list_students", raw=b"")
    assert status == 200
    assert data["error"]["code"] == "invalid_request"


def test_oversized_body_is_refused(base_url: str) -> None:
    big = {"caller_id": "P001", "role": "parent", "args": {"text": "x" * 70_000}}
    status, data, _ = _request(base_url, "POST", "/tools/log_feedback", big)
    assert status == 413
    assert data["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("length", [b"-5", b"abc"])
@pytest.mark.parametrize(
    "request_line", [b"POST /tools/list_students", b"GET /tools", b"PUT /tools"]
)
def test_bad_content_length_is_refused(base_url: str, request_line: bytes, length: bytes) -> None:
    reply = _raw(
        base_url,
        request_line + b" HTTP/1.1\r\nHost: x\r\nContent-Length: " + length + b"\r\n\r\n",
    )
    head, _, body = reply.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.0 400")
    assert json.loads(body)["error"]["code"] == "invalid_request"


def test_server_reads_the_body_before_answering_even_an_unknown_tool(base_url: str) -> None:
    """Answering and closing while the client is still sending makes the OS reset the
    connection, and the client can lose the answer. So the server waits for the body."""
    body = json.dumps({"caller_id": "P001", "role": "parent"}).encode()
    head = (
        b"POST /tools/no_such_tool HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n"
    )
    with _connect(base_url) as connection:
        connection.sendall(head)
        connection.settimeout(0.3)
        with pytest.raises(TimeoutError):
            connection.recv(1)  # no answer while the body is still on its way
        connection.settimeout(10)
        connection.sendall(body)
        reply = _read_all(connection)
    assert reply.startswith(b"HTTP/1.0 404")


def test_trailing_slash_and_query_string_are_tolerated(base_url: str) -> None:
    status, data, _ = _request(
        base_url, "POST", "/tools/list_students/?debug=1", {"caller_id": "P001", "role": "parent"}
    )
    assert status == 200
    assert data["ok"] is True
    assert _request(base_url, "GET", "/tools/")[0] == 200


def test_unexpected_failure_is_a_500_and_the_server_keeps_serving(
    base_url: str, service: ToolService, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(name: str, body: object) -> dict[str, Any]:
        raise RuntimeError("bug")

    monkeypatch.setattr(service, "call", broken)
    status, data, _ = _request(base_url, "POST", "/tools/list_students", {"caller_id": "P001"})
    assert status == 500
    assert data["error"]["code"] == "internal_error"
    monkeypatch.undo()
    assert _tool(base_url, "list_students", "P001", "parent")["ok"] is True


def _connect(base_url: str) -> socket.socket:
    parts = urlsplit(base_url)
    return socket.create_connection((parts.hostname, parts.port), timeout=10)


def _read_all(connection: socket.socket) -> bytes:
    """Read until the server closes. A reset after the reply is not a failure: http.server
    stops reading an over-long request line, and closing with bytes unread resets."""
    reply = b""
    try:
        while chunk := connection.recv(65536):
            reply += chunk
    except (ConnectionResetError, ConnectionAbortedError):
        if not reply:
            raise
    return reply


def _raw(base_url: str, request: bytes) -> bytes:
    """Send bytes no well-behaved client would send, and return the whole reply."""
    with _connect(base_url) as connection:
        connection.sendall(request)
        return _read_all(connection)


@pytest.mark.parametrize(
    "request_bytes",
    [
        b"GARBAGE\r\n\r\n",
        b"GET /tools HTTP/9.x\r\n\r\n",
        b"BREW /tools HTTP/1.1\r\nHost: x\r\n\r\n",
        b"GET /" + b"x" * 70_000 + b" HTTP/1.1\r\n\r\n",
    ],
    ids=["no-version", "bad-version", "unknown-method", "huge-url"],
)
def test_requests_http_server_rejects_itself_get_json_too(
    base_url: str, request_bytes: bytes
) -> None:
    reply = _raw(base_url, request_bytes)
    error = json.loads(reply[reply.index(b"{") :])["error"]
    assert error["code"] == "invalid_request"
    assert _tool(base_url, "list_students", "P001", "parent")["ok"] is True  # still serving


def test_head_gets_headers_but_no_body(base_url: str) -> None:
    reply = _raw(base_url, b"HEAD /tools HTTP/1.1\r\nHost: x\r\n\r\n")
    head, _, body = reply.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.0 501")
    assert b"Content-Type: application/json" in head
    assert body == b""
