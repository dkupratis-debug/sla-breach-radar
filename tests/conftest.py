from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sla_breach_radar.app import create_app


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "sla_radar_test.db")


@pytest.fixture
def app(db_path, monkeypatch):
    monkeypatch.delenv("SLA_WEBHOOK_SECRET", raising=False)
    monkeypatch.setenv("SLA_RADAR_DB_PATH", db_path)
    return create_app(db_path)


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def frozen_now():
    return datetime(2026, 12, 22, 15, 0, tzinfo=UTC)
