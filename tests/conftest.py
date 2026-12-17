"""Shared fixtures: the real dataset, and editable copies of it for loader tests."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from assistant_tools.dataset import Dataset, load_dataset

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture
def dataset() -> Dataset:
    return load_dataset(DATA_DIR)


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
