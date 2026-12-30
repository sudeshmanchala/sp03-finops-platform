"""Tests for the SP-03 EC2 Rightsizing Advisor engine and API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.rightsizing.engine import analyze_rightsizing, evaluate_instance, load_json

CATALOG = load_json(Path("fixtures/rightsizing/catalog.json"))


def _by_id(report: dict) -> dict[str, dict]:
    return {row["instance_id"]: row for row in report["instances"]}


def test_all_13_spec_cases_and_total_saving():
    report = analyze_rightsizing()
    assert report["label"] == "Projected, advice only"
    assert report["advice_only"] is True
    assert report["summary"]["total_projected_monthly_saving"] == 424.08

    rows = _by_id(report)
    assert len(rows) == 13

    assert rows["rs-a"]["status"] == "possible"
    assert rows["rs-a"]["suggested_type"] == "t3.medium"
    assert rows["rs-a"]["projected_monthly_saving"] == 36.0
    assert rows["rs-a"]["after"] == {
        "cpu_avg_pct": 12.0,
        "cpu_p95_pct": 18.0,
        "mem_avg_pct": 50.0,
        "mem_p95_pct": 60.0,
    }
    assert "Public IP address will change" in rows["rs-a"]["notes"]
    assert any("load balancer" in n for n in rows["rs-a"]["notes"])

    assert rows["rs-b"]["status"] == "possible"
    assert rows["rs-b"]["suggested_type"] == "t3.medium"
    assert rows["rs-b"]["projected_monthly_saving"] == 36.0
    assert "Public IP will not change" in rows["rs-b"]["notes"]

    assert rows["rs-c"]["status"] == "possible"
    assert rows["rs-c"]["suggested_type"] == "t3.small"
    assert rows["rs-c"]["projected_monthly_saving"] == 54.0
    assert "No public IP" in rows["rs-c"]["notes"]

    assert rows["rs-d"]["status"] == "not_possible"
    assert "memory" in rows["rs-d"]["reason"].lower()

    assert rows["rs-e"]["status"] == "not_possible"
    assert "baseline" in rows["rs-e"]["reason"].lower()

    assert rows["rs-f"]["status"] == "insufficient_data"

    assert rows["rs-g"]["status"] == "not_possible"
    assert "prod" in rows["rs-g"]["reason"].lower()

    assert rows["rs-h"]["status"] == "not_possible"
    assert "idle" in rows["rs-h"]["reason"].lower()

    assert rows["rs-i"]["status"] == "possible"
    assert rows["rs-i"]["suggested_type"] == "m5.large"
    assert rows["rs-i"]["projected_monthly_saving"] == 207.36

    assert rows["rs-j"]["status"] == "not_possible"
    assert "memory" in rows["rs-j"]["reason"].lower()

    assert rows["rs-k"]["status"] == "possible"
    assert rows["rs-k"]["suggested_type"] == "r5.large"
    assert rows["rs-k"]["projected_monthly_saving"] == 90.72

    assert rows["rs-l"]["status"] == "not_possible"
    assert "smallest" in rows["rs-l"]["reason"].lower()

    assert rows["rs-m"]["status"] == "manual_review"


def test_repeated_date_counts_as_one_day():
    repeated = [
        {"date": "2026-12-01", "cpu_avg_pct": 12, "cpu_p95_pct": 18, "mem_avg_pct": 25, "mem_p95_pct": 30}
        for _ in range(30)
    ]
    inst = {
        "instance_id": "rs-dup",
        "instance_type": "t3.large",
        "state": "running",
        "env": "lab",
        "owner": "team-alpha",
        "protected": False,
        "purchase_option": "on-demand",
        "architecture": "x86_64",
        "root_device_type": "ebs",
        "attached_volume_count": 1,
        "public_ip_type": "unknown",
        "daily_metrics": repeated,
    }
    res = evaluate_instance(inst, CATALOG)
    assert res["status"] == "insufficient_data"


def test_spot_instance_and_unknown_ip_note():
    spot = {
        "instance_id": "rs-spot",
        "instance_type": "t3.large",
        "state": "running",
        "env": "lab",
        "owner": "team-alpha",
        "protected": False,
        "purchase_option": "spot",
        "daily_metrics": [],
    }
    assert evaluate_instance(spot, CATALOG)["status"] == "not_possible"
    assert "spot" in evaluate_instance(spot, CATALOG)["reason"].lower()

    days = [
        {"date": f"2026-12-{d:02d}", "cpu_avg_pct": 12, "cpu_p95_pct": 18, "mem_avg_pct": 25, "mem_p95_pct": 30}
        for d in range(1, 31)
    ]
    unknown_ip = {
        "instance_id": "rs-unk-ip",
        "instance_type": "t3.large",
        "state": "running",
        "env": "lab",
        "owner": "team-alpha",
        "protected": False,
        "purchase_option": "on-demand",
        "architecture": "x86_64",
        "root_device_type": "ebs",
        "attached_volume_count": 1,
        "public_ip_type": "unknown",
        "daily_metrics": days,
    }
    res = evaluate_instance(unknown_ip, CATALOG)
    assert "Public IP may change" in res["notes"]


def test_existing_billing_totals_unchanged():
    billing = json.loads(Path("fixtures/billing.json").read_text(encoding="utf-8"))
    # Original $316.00 + i-lab-oversized-01 ($72.00) + i-lab-m5-01 ($276.48) = $664.48
    assert billing["expected_total_cost"] == 664.48
    assert round(sum(float(r["cost"]) for r in billing["records"]), 2) == 664.48


def test_rightsizing_api_auth_and_panel_script():
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app

    client = TestClient(app)

    # Missing API key must be rejected
    assert client.get("/rightsizing").status_code == 401

    # Valid manager API key returns unified main-pipeline EC2 instances (9 EC2s, 2 downgradable)
    ok = client.get("/rightsizing", headers={"X-API-Key": settings.api_key_manager})
    assert ok.status_code == 200
    data = ok.json()
    assert data["summary"]["total_instances"] == 9
    assert data["summary"]["counts"]["possible"] == 2
    assert data["summary"]["total_projected_monthly_saving"] == 243.36
    by_id = {r["instance_id"]: r for r in data["instances"]}
    assert by_id["i-lab-oversized-01"]["suggested_type"] == "t3.medium"
    assert by_id["i-lab-m5-01"]["suggested_type"] == "m5.large"

    # POST /rightsizing with explicit fixture source works identically
    ok_post = client.post("/rightsizing", json={"data_source": "fixture"}, headers={"X-API-Key": settings.api_key_manager})
    assert ok_post.status_code == 200
    assert ok_post.json()["summary"]["total_projected_monthly_saving"] == 243.36

    # Panel JS is served cleanly and holds no hardcoded fixture data
    panel = client.get("/rightsizing/panel.js")
    assert panel.status_code == 200
    assert "rs-a" not in panel.text
    assert "esc(" in panel.text
