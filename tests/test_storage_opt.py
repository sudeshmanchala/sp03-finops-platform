"""Tests for the isolated advice-only EBS Storage Optimizer."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.storage_opt.engine import analyze_volumes, load_fixture_volumes


def test_storage_opt_detects_unattached_and_gp2_savings():
    volumes = load_fixture_volumes()
    report = analyze_volumes(volumes, data_source="fixture")

    assert report["label"] == "Projected, advice only"
    assert report["advice_only"] is True
    assert report["summary"]["total_volumes"] == 6

    by_id = {v["volume_id"]: v for v in report["volumes"]}
    assert by_id["vol-lab-unattached-01"]["status"] == "unattached_delete"
    assert by_id["vol-lab-unattached-01"]["projected_monthly_saving"] == 8.0

    assert by_id["vol-lab-gp2-01"]["status"] == "gp2_to_gp3"
    assert by_id["vol-lab-gp2-01"]["projected_monthly_saving"] == 10.0

    assert by_id["vol-lab-gp2-unattached-02"]["status"] == "unattached_delete"
    assert by_id["vol-lab-gp2-unattached-02"]["projected_monthly_saving"] == 20.0

    assert by_id["vol-prod-gp2-01"]["status"] == "gp2_to_gp3_review"
    assert by_id["vol-prod-gp2-01"]["projected_monthly_saving"] == 20.0

    assert by_id["vol-lab-gp3-ok-01"]["status"] == "optimal"
    assert by_id["vol-unowned-gp2-01"]["status"] == "missing_owner"
    assert by_id["vol-unowned-gp2-01"]["projected_monthly_saving"] == 0.0

    # Total projected saving: $8 + $10 + $20 + $20 = $58.00/mo
    assert report["summary"]["total_projected_monthly_saving"] == 58.0


def test_storage_opt_api_auth_and_panel_js():
    client = TestClient(app)

    assert client.get("/storage-opt").status_code == 401
    ok = client.get("/storage-opt", headers={"X-API-Key": settings.api_key_manager})
    assert ok.status_code == 200
    assert ok.json()["summary"]["total_projected_monthly_saving"] == 58.0

    panel = client.get("/storage-opt/panel.js")
    assert panel.status_code == 200
    assert "esc(" in panel.text
