"""Shared fixtures. Every test gets a fresh service on the real dataset and its own
actions log in a temporary folder, so tests never depend on each other."""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from assistant_tools.dataset import Dataset, load_dataset
from assistant_tools.server import make_server
from assistant_tools.service import ToolService
from assistant_tools.state import State

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

Envelope = dict[str, Any]
Call = Callable[..., Envelope]


@pytest.fixture
def dataset() -> Dataset:
    return load_dataset(DATA_DIR)


@pytest.fixture
def log_path(tmp_path: Path) -> Path:
    return tmp_path / "actions_log.jsonl"


@pytest.fixture
def state(log_path: Path) -> State:
    return State(DATA_DIR, log_path)


@pytest.fixture
def service(state: State) -> ToolService:
    return ToolService(state)


@pytest.fixture
def call(service: ToolService) -> Call:
    """call(tool, caller_id, role, **args) -> the response envelope."""

    def _call(tool: str, caller_id: str, role: str, **args: Any) -> Envelope:
        return service.call(tool, {"caller_id": caller_id, "role": role, "args": args})

    return _call


def ok(envelope: Envelope) -> Any:
    assert envelope["ok"] is True, envelope
    return envelope["data"]


def error_code(envelope: Envelope) -> str:
    assert envelope["ok"] is False, envelope
    assert set(envelope["error"]) == {"code", "message"}
    assert envelope["error"]["message"]
    return str(envelope["error"]["code"])


def log_lines(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture
def data_copy(tmp_path: Path) -> Callable[..., Path]:
    """Copy the dataset to a temp folder, optionally editing one file, for loader tests."""

    def _copy(edit_file: str | None = None, edit: Callable[[Any], Any] | None = None) -> Path:
        target = tmp_path / "data"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(DATA_DIR, target)
        if edit_file and edit:
            path = target / edit_file
            content = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(json.dumps(edit(content)), encoding="utf-8")
        return target

    return _copy


@pytest.fixture
def base_url(service: ToolService) -> Iterator[str]:
    """A real HTTP server on a free port, for end-to-end tests."""
    server = make_server(service, "127.0.0.1", 0)
    # A short poll interval keeps shutdown() quick: it waits for the loop to notice.
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
