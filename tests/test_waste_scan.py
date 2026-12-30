"""Tests for the isolated AWS Waste Scanner (EIPs, Snapshots, Load Balancers, RDS)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.waste_scan.engine import analyze_waste, load_fixture_waste


def test_waste_scan_detects_all_four_categories_and_protects_prod():
    report = analyze_waste(load_fixture_waste(), data_source="fixture")

    assert report["label"] == "Projected, advice only"
    assert report["summary"]["total_resources"] == 8
    assert report["summary"]["counts"]["waste_found"] == 4
    assert report["summary"]["counts"]["manual_review"] == 2  # prod snapshot + prod RDS

    by_id = {r["resource_id"]: r for r in report["resources"]}
    assert by_id["eipalloc-lab-unused-01"]["status"] == "waste_found"
    assert by_id["eipalloc-lab-unused-01"]["projected_monthly_saving"] == 3.60

    assert by_id["snap-lab-old-01"]["status"] == "waste_found"
    assert by_id["snap-lab-old-01"]["projected_monthly_saving"] == 10.00

    assert by_id["alb-lab-empty-01"]["status"] == "waste_found"
    assert by_id["alb-lab-empty-01"]["projected_monthly_saving"] == 18.00

    assert by_id["db-lab-idle-01"]["status"] == "waste_found"
    assert by_id["db-lab-idle-01"]["projected_monthly_saving"] == 48.96

    # Prod resources are never suggested for auto-deletion/stop
    assert by_id["snap-prod-old-01"]["status"] == "manual_review"
    assert by_id["db-prod-main-01"]["status"] == "manual_review"
    assert by_id["alb-prod-active-01"]["status"] == "optimal"

    # Total: 3.60 + 10.00 + 18.00 + 48.96 = 80.56
    assert report["summary"]["total_projected_monthly_saving"] == 80.56


def test_waste_scan_api_auth_and_panel_js():
    client = TestClient(app)

    assert client.get("/waste-scan").status_code == 401
    ok = client.get("/waste-scan", headers={"X-API-Key": settings.api_key_manager})
    assert ok.status_code == 200
    assert ok.json()["summary"]["total_projected_monthly_saving"] == 80.56

    panel = client.get("/waste-scan/panel.js")
    assert panel.status_code == 200
    assert "esc(" in panel.text
