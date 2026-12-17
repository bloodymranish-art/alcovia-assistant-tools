"""The one-command start documented in the README really starts the service."""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from assistant_tools.__main__ import main

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_python_dash_m_starts_the_service(tmp_path: Path) -> None:
    port = _free_port()
    log = tmp_path / "actions_log.jsonl"
    process = subprocess.Popen(
        [sys.executable, "-m", "assistant_tools", "--port", str(port), "--actions-log", str(log)],
        cwd=PROJECT_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 15
        while True:
            try:
                with urllib.request.urlopen(f"{base}/health", timeout=1) as response:
                    assert json.load(response)["ok"] is True
                break
            except (urllib.error.URLError, ConnectionError):
                if time.monotonic() > deadline or process.poll() is not None:
                    pytest.fail("the service did not start")
                time.sleep(0.2)

        body = json.dumps(
            {"caller_id": "ST010", "role": "teen", "args": {"text": "Loved the workshop"}}
        ).encode()
        request = urllib.request.Request(
            f"{base}/tools/log_feedback", data=body, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            assert json.load(response)["data"]["feedback"]["feedback_id"] == "FB-0001"
        assert json.loads(log.read_text(encoding="utf-8"))["tool"] == "log_feedback"
    finally:
        process.terminate()
        output = process.communicate(timeout=10)[0].decode("utf-8", "replace")
    assert "data: session S057 appears twice" in output  # data fixes are logged at startup
    assert "Loved the workshop" not in output  # request bodies are never logged


def test_broken_data_stops_startup_with_a_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert main(["--data-dir", str(tmp_path / "missing"), "--port", "0"]) == 1
    assert "cannot start" in caplog.text


class _FakeServer:
    """Stands in for the HTTP server: 'runs' until Ctrl+C, then records that it closed."""

    server_address = ("127.0.0.1", 8123)
    closed = False

    def serve_forever(self) -> None:
        raise KeyboardInterrupt

    def server_close(self) -> None:
        self.closed = True


def test_startup_reports_fixes_and_replays_then_stops_cleanly_on_ctrl_c(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="assistant_tools")
    fake = _FakeServer()
    monkeypatch.setattr("assistant_tools.__main__.make_server", lambda *args: fake)
    log = tmp_path / "actions_log.jsonl"
    entry = {"seq": 1, "tool": "log_feedback", "student_id": "ST010", "result": {}}
    log.write_text(json.dumps(entry) + "\n", encoding="utf-8")

    assert main(["--actions-log", str(log)]) == 0
    assert fake.closed
    assert "data: student ST011: name ' aarav khanna' read as 'Aarav Khanna'" in caplog.text
    assert "replayed 1 action(s)" in caplog.text
    assert "serving on http://127.0.0.1:8123 (now = 2026-12-21T10:00:00+05:30)" in caplog.text
