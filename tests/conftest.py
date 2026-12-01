"""Shared fixtures. Fake Dochub arrives in later tasks."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio.app import create_app


@pytest.fixture
def studio_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = tmp_path / "studio-data"
    data.mkdir()
    monkeypatch.setenv("STUDIO_DATA", str(data))
    return data


@pytest.fixture(autouse=True)
def _isolate_studio_data(studio_data: Path) -> Path:
    return studio_data


@pytest.fixture
def client(studio_data: Path) -> TestClient:
    with TestClient(create_app()) as test_client:
        yield test_client
