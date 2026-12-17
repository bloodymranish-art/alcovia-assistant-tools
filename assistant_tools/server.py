"""The HTTP layer: routes, JSON in and out, status codes. No business rules live here.

Status codes:
- 200 for every request that reached a tool, whether the tool said yes or no. A tool's
  refusal is an answer for the model ({"ok": false, ...}), not a transport failure.
- 400 when the body is not JSON, 404 for an unknown path or tool, 405 for a wrong
  method, 413 for an oversized body, 500 if the service itself fails. These come with
  the same envelope, so a client can always read ``error.message``; so do the errors
  http.server raises itself (e.g. 501 for an unknown method).

Request bodies are never logged: they hold children's information.
"""

from __future__ import annotations

import contextlib
import json
import logging
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from .errors import ErrorCode
from .service import ToolService

log = logging.getLogger("assistant_tools.http")

MAX_BODY_BYTES = 64 * 1024  # a tool call is a few hundred bytes
MAX_DISCARD_BYTES = 1024 * 1024  # how much of an oversized body is read and dropped


class ToolServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], service: ToolService) -> None:
        super().__init__(address, _Handler)
        self.service = service


def make_server(service: ToolService, host: str, port: int) -> ToolServer:
    """Bind the service to ``host:port`` (port 0 picks a free port, used by the tests)."""
    return ToolServer((host, port), service)


class _Handler(BaseHTTPRequestHandler):
    server: ToolServer
    server_version = "AlcoviaAssistantTools/1.0"
    timeout = 15  # seconds; a client that never finishes sending cannot hold a thread forever

    # -- routes ---------------------------------------------------------------

    def do_GET(self) -> None:
        if self._read_body() is None:
            return
        path = self._path()
        if path == "/tools":
            self._send(HTTPStatus.OK, self.server.service.describe())
        elif path == "/health":
            self._send(HTTPStatus.OK, {"ok": True, "data": {"status": "up"}})
        elif path == "/reset" or path.startswith("/tools/"):
            self._error(HTTPStatus.METHOD_NOT_ALLOWED, ErrorCode.INVALID_REQUEST, "Use POST.")
        else:
            self._unknown_path(path)

    def do_POST(self) -> None:
        body = self._read_body()
        if body is None:
            return
        path = self._path()
        if path == "/reset":
            self._send(HTTPStatus.OK, self.server.service.reset())
        elif path.startswith("/tools/"):
            self._call_tool(path.removeprefix("/tools/"), body)
        elif path == "/tools":
            self._error(
                HTTPStatus.METHOD_NOT_ALLOWED,
                ErrorCode.INVALID_REQUEST,
                "Use GET /tools to list tools, or POST /tools/<tool_name> to call one.",
            )
        else:
            self._unknown_path(path)

    def do_PUT(self) -> None:
        self._wrong_method()

    def do_PATCH(self) -> None:
        self._wrong_method()

    def do_DELETE(self) -> None:
        self._wrong_method()

    def do_OPTIONS(self) -> None:
        self._wrong_method()

    def _call_tool(self, name: str, body: bytes) -> None:
        service = self.server.service
        if not service.has_tool(name):
            self._error(
                HTTPStatus.NOT_FOUND,
                ErrorCode.NOT_FOUND,
                f"There is no tool named {name!r}. GET /tools lists the available tools.",
            )
            return
        try:
            payload = json.loads(body) if body.strip() else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._error(
                HTTPStatus.BAD_REQUEST, ErrorCode.INVALID_REQUEST, "The body is not valid JSON."
            )
            return
        self._send(HTTPStatus.OK, service.call(name, payload))

    # -- plumbing -------------------------------------------------------------

    def _path(self) -> str:
        path = urlsplit(self.path).path
        return path.rstrip("/") or "/"

    def _read_body(self) -> bytes | None:
        """Read the whole request body before answering, even when it will not be used.

        If the server closes a connection while request bytes are still unread, the OS
        resets it and the client can lose the response. Returns None after an error
        response has been sent.
        """
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            self._error(HTTPStatus.BAD_REQUEST, ErrorCode.INVALID_REQUEST, "Bad Content-Length.")
            return None
        if length > MAX_BODY_BYTES:
            self._discard(length)
            self._error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                ErrorCode.INVALID_REQUEST,
                f"The request body is larger than {MAX_BODY_BYTES} bytes.",
            )
            return None
        return self.rfile.read(length)

    def _discard(self, length: int) -> None:
        """Read and drop an oversized body in small pieces. Past MAX_DISCARD_BYTES the
        client is misbehaving: stop reading and let the connection close."""
        remaining = min(length, MAX_DISCARD_BYTES)
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, MAX_BODY_BYTES))
            if not chunk:
                return
            remaining -= len(chunk)

    def _unknown_path(self, path: str) -> None:
        self._error(
            HTTPStatus.NOT_FOUND,
            ErrorCode.NOT_FOUND,
            f"No endpoint at {path}. Use GET /tools, POST /tools/<tool_name> or POST /reset.",
        )

    def _wrong_method(self) -> None:
        if self._read_body() is None:
            return
        self._error(
            HTTPStatus.METHOD_NOT_ALLOWED,
            ErrorCode.INVALID_REQUEST,
            "Use GET /tools, POST /tools/<tool_name> or POST /reset.",
        )

    def _error(self, status: HTTPStatus, code: ErrorCode, message: str) -> None:
        self._send(status, {"ok": False, "error": {"code": code.value, "message": message}})

    def _send(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":  # a HEAD response carries the headers only
            self.wfile.write(body)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Answer with the JSON envelope instead of http.server's HTML error page.

        http.server calls this itself for requests it rejects before any route runs:
        a malformed request line, an unknown method such as HEAD, an over-long URL.
        """
        status = HTTPStatus(code)
        self.close_connection = True
        self._error(status, ErrorCode.INVALID_REQUEST, message or status.phrase)

    def handle_one_request(self) -> None:
        """Wrap each request so an unexpected bug becomes a 500 with the usual envelope."""
        self._started = time.perf_counter()
        try:
            super().handle_one_request()
        except Exception:
            log.exception("unhandled error while serving %s", getattr(self, "path", "?"))
            with contextlib.suppress(OSError):  # the client may have gone away
                self._send(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": {
                            "code": "internal_error",
                            "message": (
                                "The service hit an unexpected error. If this was an action, "
                                "check its effect (e.g. with list_sessions) before retrying."
                            ),
                        },
                    },
                )

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        elapsed_ms = (time.perf_counter() - self._started) * 1000
        # Method and path are unset when the request line itself could not be parsed.
        method = self.command or "-"
        path = getattr(self, "path", "-")
        log.info("%s %s -> %s (%.1f ms)", method, path, code, elapsed_ms)

    def log_message(self, format: str, *args: Any) -> None:
        log.warning(format, *args)  # http.server's own problems, e.g. a request timing out
