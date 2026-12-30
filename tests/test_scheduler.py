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


def test_scheduler_decisions_persistence_and_notify_dry_run(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "sqlite")
    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "sched.db"))
    monkeypatch.setattr(settings, "smtp_host", "")

    from app.scheduler.router import build_router
    from fastapi import FastAPI
    from app.main import require_manager

    test_app = FastAPI()
    test_app.include_router(build_router(require_manager))
    client = TestClient(test_app)
    hdr = {"X-API-Key": settings.api_key_manager}

    # Saving a prod instance must be rejected
    bad = client.post(
        "/scheduler/decisions",
        json={"instance_id": "i-prod-critical-01", "decision": "plan", "env": "prod"},
        headers=hdr,
    )
    assert bad.status_code == 403

    # Save a lab instance to Plan Schedule
    ok = client.post(
        "/scheduler/decisions",
        json={
            "instance_id": "i-lab-oversized-01",
            "decision": "plan",
            "instance_type": "t3.large",
            "env": "lab",
            "owner": "team-alpha",
            "active_window": "09:00–17:00 UTC",
            "off_window": "17:00–09:00 UTC",
            "projected_monthly_saving": 48.0,
        },
        headers=hdr,
    )
    assert ok.status_code == 200
    assert ok.json()["decided_by"] == "manager"

    listed = client.get("/scheduler/decisions", headers=hdr).json()
    assert listed["planned_count"] == 1
    assert listed["total_planned_monthly_saving"] == 48.0

    # Dry-run manager email notification
    mail = client.post("/scheduler/notify-manager", json={"recipient": "manager@example.com"}, headers=hdr)
    assert mail.status_code == 200
    mdata = mail.json()
    assert mdata["mode"] == "dry_run"
    assert mdata["sent"] is False
    assert "i-lab-oversized-01" in mdata["body"]
    assert "turned off now" in mdata["body"]

    # Delete saved decision
    assert client.delete("/scheduler/decisions/i-lab-oversized-01", headers=hdr).status_code == 200
    assert client.get("/scheduler/decisions", headers=hdr).json()["planned_count"] == 0


def test_trigger_worker_fires_once_per_day(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from app.scheduler.reminder import check_and_fire_triggers
    from app.scheduler.router import _to_utc_hhmm
    from app.scheduler.store import ScheduleDecisionStore

    monkeypatch.setattr(settings, "storage_backend", "sqlite")
    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "trig.db"))
    monkeypatch.setattr(settings, "smtp_host", "")

    assert _to_utc_hhmm("12:30", "IST") == "07:00"
    assert _to_utc_hhmm("13:00", "IST") == "07:30"
    assert _to_utc_hhmm("13:30", "IST") == "08:00"

    store = ScheduleDecisionStore(backend="sqlite", db_path=str(tmp_path / "trig.db"))
    store.upsert(
        {
            "owner_id": "manager@example.com",
            "instance_id": "i-lab-oversized-01",
            "decision": "plan",
            "instance_type": "t3.large",
            "env": "lab",
            "owner": "team-alpha",
            "active_window": "09:00–17:00 UTC",
            "off_window": "17:00–09:00 UTC",
            "projected_monthly_saving": 48.0,
            "decided_by": "manager@example.com",
        }
    )
    assert store.set_trigger("manager@example.com", "i-lab-oversized-01", True, "07:00") is True

    # Before 07:00 UTC: nothing fires
    assert check_and_fire_triggers(store, now_utc=datetime(2026, 12, 30, 6, 59, tzinfo=timezone.utc)) == []

    # At 07:00 UTC (12:30 IST): fires once to manager@example.com
    fired = check_and_fire_triggers(store, now_utc=datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc))
    assert len(fired) == 1
    assert fired[0]["recipient"] == "manager@example.com"
    assert fired[0]["instance_id"] == "i-lab-oversized-01"

    # Same minute again: does NOT send duplicate email
    assert check_and_fire_triggers(store, now_utc=datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc)) == []
