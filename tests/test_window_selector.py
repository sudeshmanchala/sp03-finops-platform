"""Tests for the configurable evaluation window selector (1, 7, 15, 30 days)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import required_metric_days, settings
from app.main import app

client = TestClient(app)
MANAGER_HEADERS = {"X-API-Key": settings.api_key_manager}


def test_required_metric_days_formula():
    assert required_metric_days(1) == 1
    assert required_metric_days(7) == 7
    assert required_metric_days(15) == 14
    assert required_metric_days(30) == 27


@pytest.mark.parametrize("days,expected_min", [(1, 1), (7, 7), (15, 14), (30, 27)])
def test_pipeline_honors_selected_window_days(days: int, expected_min: int, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "data_source", "fixture")

    resp = client.post("/runs", json={"data_source": "fixture", "window_days": days}, headers=MANAGER_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["window_days"] == days
    assert data["min_required_days"] == expected_min
    assert data["reconciled_within_tolerance"] is True

    # Billing total scales proportionally to chosen window ($664.48 / 30 * days)
    expected_scaled = round((664.48 / 30.0) * days, 2)
    assert abs(data["total_30d_cost"] - expected_scaled) <= 0.10


def test_rightsizing_and_scheduler_honor_1_day_window():
    rs = client.post("/rightsizing", json={"data_source": "fixture", "window_days": 1}, headers=MANAGER_HEADERS)
    assert rs.status_code == 200
    rs_data = rs.json()
    assert rs_data["window_days"] == 1
    assert rs_data["min_required_days"] == 1
    assert "1d sample" in rs_data["label"]
    assert rs_data["summary"]["counts"]["possible"] == 2

    sc = client.post("/scheduler", json={"data_source": "fixture", "window_days": 1}, headers=MANAGER_HEADERS)
    assert sc.status_code == 200
    sc_data = sc.json()
    assert sc_data["window_days"] == 1
    assert "1d sample" in sc_data["label"]
