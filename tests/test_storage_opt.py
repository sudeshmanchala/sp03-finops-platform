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
    assert report["summary"]["total_volumes"] == 8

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

    assert by_id["vol-lab-io1-low-iops"]["status"] == "io_to_gp3"
    assert by_id["vol-lab-io1-low-iops"]["projected_monthly_saving"] == 9.0

    assert by_id["vol-lab-st1-cold"]["status"] == "st1_to_sc1"
    assert by_id["vol-lab-st1-cold"]["projected_monthly_saving"] == 30.0

    # Total projected saving: $8 + $10 + $20 + $20 + $9 + $30 = $97.00/mo
    assert report["summary"]["total_projected_monthly_saving"] == 97.0


def test_storage_opt_api_auth_and_panel_js():
    client = TestClient(app)

    assert client.get("/storage-opt").status_code == 401
    ok = client.get("/storage-opt", headers={"X-API-Key": settings.api_key_manager})
    assert ok.status_code == 200
    assert ok.json()["summary"]["total_projected_monthly_saving"] == 97.0

    panel = client.get("/storage-opt/panel.js")
    assert panel.status_code == 200
    assert "esc(" in panel.text


def test_live_ebs_cloudwatch_metrics_helper():
    from datetime import datetime, timezone
    from app.storage_opt.router import _fetch_volume_iops_metrics

    class FakeCW:
        def get_metric_statistics(self, MetricName, **kwargs):
            ts = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
            if MetricName == "VolumeReadOps":
                return {"Datapoints": [{"Timestamp": ts, "Sum": 360000.0}]}  # 100 read IOPS
            if MetricName == "VolumeWriteOps":
                return {"Datapoints": [{"Timestamp": ts, "Sum": 180000.0}]}  # 50 write IOPS
            return {"Datapoints": []}

    max_iops, avg_daily = _fetch_volume_iops_metrics(FakeCW(), "vol-live-123", window_days=30)
    assert max_iops == 150.0
    assert avg_daily == 18000.0
