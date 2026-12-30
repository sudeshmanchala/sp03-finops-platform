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
    assert report["summary"]["total_instances"] == 9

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

    # i-lab-stop-5pm: 5:00 PM - 6:00 PM IST stop window (11:30-12:30 UTC)
    stop5 = by_id["i-lab-stop-5pm"]
    assert stop5["status"] == "schedule_recommended"
    assert stop5["active_window"] == "12:30–11:30 UTC"
    assert stop5["off_window"] == "11:30–12:30 UTC"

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
    assert ok.json()["summary"]["counts"]["schedule_recommended"] == 5

    panel = client.get("/scheduler/panel.js")
    assert panel.status_code == 200
    assert "esc(" in panel.text


def test_scheduler_decisions_persistence_and_notify_dry_run(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "storage_backend", "sqlite")
    monkeypatch.setattr(settings, "sqlite_path", str(tmp_path / "sched.db"))
    monkeypatch.setattr(settings, "resend_api_key", "")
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
    assert ok.json()["trigger_enabled"] is True
    assert ok.json()["trigger_time_utc"] == "17:00"

    listed = client.get("/scheduler/decisions", headers=hdr).json()
    assert listed["planned_count"] == 1
    assert listed["total_planned_monthly_saving"] == 48.0
    assert listed["decisions"][0]["trigger_enabled"] is True
    assert listed["decisions"][0]["trigger_time_utc"] == "17:00"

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
    monkeypatch.setattr(settings, "resend_api_key", "")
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
    assert "note" in fired[0]

    # Same minute again: does NOT send duplicate email
    assert check_and_fire_triggers(store, now_utc=datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc)) == []


def test_per_user_resend_key_is_masked_and_used_in_trigger(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from fastapi import FastAPI, Header, HTTPException
    from app.auth.store import AuthStore
    from app.scheduler.reminder import check_and_fire_triggers
    from app.scheduler.router import build_router
    from app.scheduler.store import ScheduleDecisionStore

    db_file = str(tmp_path / "per_user.db")
    monkeypatch.setattr(settings, "storage_backend", "sqlite")
    monkeypatch.setattr(settings, "sqlite_path", db_file)
    monkeypatch.setattr(settings, "resend_api_key", "")
    monkeypatch.setattr(settings, "smtp_host", "")

    auth_store = AuthStore(backend="sqlite", db_path=db_file)
    user = auth_store.create_user(email="alice@example.com", name="Alice", password="password123")
    token = auth_store.create_session(user["user_id"])

    def fake_require_manager(authorization: str = Header(default="")) -> str:
        if authorization.startswith("Bearer "):
            u = auth_store.get_user_by_token(authorization[7:])
            if u:
                return u["email"]
        raise HTTPException(status_code=401, detail="Unauthorized")

    test_app = FastAPI()
    test_app.include_router(build_router(fake_require_manager, auth_store=auth_store))
    client = TestClient(test_app)
    hdr = {"Authorization": f"Bearer {token}"}

    # Invalid key rejected
    assert client.post("/scheduler/email-config", json={"resend_api_key": "bad"}, headers=hdr).status_code == 400

    # Valid key saved, raw key never returned
    raw_key = "re_test_1234567890_ABCD"
    saved = client.post("/scheduler/email-config", json={"resend_api_key": raw_key}, headers=hdr)
    assert saved.status_code == 200
    assert saved.json()["configured"] is True
    assert saved.json()["masked_key"] == "re_...ABCD"
    assert raw_key not in saved.text

    listed = client.get("/scheduler/decisions", headers=hdr)
    assert listed.status_code == 200
    assert listed.json()["resend_key_configured"] is True
    assert listed.json()["resend_key_masked"] == "re_...ABCD"
    assert raw_key not in listed.text

    # Trigger worker uses Alice's own key
    captured = {}

    def fake_send(planned, recipient, requested_by, resend_api_key=None):
        captured["recipient"] = recipient
        captured["resend_api_key"] = resend_api_key
        return {"mode": "resend", "sent": True, "subject": "Reminder", "note": "ok"}

    monkeypatch.setattr("app.scheduler.reminder.send_manager_notification", fake_send)

    sched_store = ScheduleDecisionStore(backend="sqlite", db_path=db_file)
    sched_store.upsert(
        {
            "owner_id": "alice@example.com",
            "instance_id": "i-lab-m5-01",
            "decision": "plan",
            "instance_type": "m5.2xlarge",
            "env": "lab",
            "owner": "team-a",
            "active_window": "08:00–16:00 UTC",
            "off_window": "16:00–08:00 UTC",
            "projected_monthly_saving": 184.32,
            "decided_by": "alice@example.com",
        }
    )
    sched_store.set_trigger("alice@example.com", "i-lab-m5-01", True, "16:00")

    fired = check_and_fire_triggers(
        sched_store,
        now_utc=datetime(2026, 12, 30, 16, 0, tzinfo=timezone.utc),
        auth_store=auth_store,
    )
    assert len(fired) == 1
    assert captured["recipient"] == "alice@example.com"
    assert captured["resend_api_key"] == raw_key

    # Delete key
    assert client.delete("/scheduler/email-config", headers=hdr).status_code == 200
    assert client.get("/scheduler/decisions", headers=hdr).json()["resend_key_configured"] is False
