"""Tests for the SP-03 EC2 Schedule Advisor (engine & API)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.scheduler.engine import analyze_schedules, load_fixture_profiles
from mcp_servers.readonly_mcp import get_inventory_resources


def test_scheduler_detects_active_windows_and_savings():
    inventory = get_inventory_resources(data_source="fixture")
    for item in inventory:
        if item.get("resource_type") == "compute":
            item["state"] = "running"
    profiles = load_fixture_profiles()
    report = analyze_schedules(inventory, profiles, data_source="fixture")

    assert report["label"] == "Projected, advice only"
    assert report["summary"]["total_instances"] == 7

    by_id = {r["instance_id"]: r for r in report["instances"]}

    # i-lab-oversized-01: active 09:00–17:00 UTC (8h/day), idle 16h/day -> $48.00/mo (66.7%)
    ov = by_id["i-lab-oversized-01"]
    assert ov["status"] == "schedule_recommended"
    assert ov["active_window"] == "09:00–17:00 UTC"
    assert ov["idle_hours_per_day"] == 16
    assert ov["projected_monthly_saving"] == 48.0
    assert ov["saving_pct"] == 66.7

    # i-lab-m5-01: active 08:00–16:00 UTC (8h/day), idle 16h/day -> $184.32/mo
    m5 = by_id["i-lab-m5-01"]
    assert m5["status"] == "schedule_recommended"
    assert m5["active_window"] == "08:00–16:00 UTC"
    assert m5["projected_monthly_saving"] == 184.32

    # Safety exclusions
    assert by_id["i-prod-critical-01"]["status"] == "not_eligible"
    assert by_id["i-unowned-01"]["status"] == "not_eligible"
    assert by_id["i-lab-idle-01"]["status"] == "idle_all_day"
    assert by_id["i-inject-01"]["status"] == "always_active"


def test_scheduler_api_auth_and_panel_js():
    client = TestClient(app)

    assert client.get("/scheduler").status_code == 401
    ok = client.get("/scheduler", headers={"X-API-Key": settings.api_key_manager})
    assert ok.status_code == 200
    assert ok.json()["summary"]["counts"]["schedule_recommended"] == 3

    panel = client.get("/scheduler/panel.js")
    assert panel.status_code == 200
    assert "esc(" in panel.text
