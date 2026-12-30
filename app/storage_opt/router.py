"""FastAPI router for the isolated EBS Storage Optimizer (advice-only)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from fastapi import APIRouter, Body, Depends
from fastapi.responses import Response

from app.schemas import RunRequest
from app.storage_opt.engine import analyze_volumes, load_fixture_volumes
from mcp_servers.readonly_mcp import _readonly_session

PANEL_JS_PATH = Path(__file__).parent / "panel.js"


def _fetch_volume_iops_metrics(cw_client, volume_id: str, window_days: int) -> tuple[Optional[float], Optional[float]]:
    """Fetch AWS/EBS VolumeReadOps + VolumeWriteOps from CloudWatch.

    Returns (max_observed_iops, avg_daily_ops).
    """
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=max(1, window_days))
    period = 3600
    ops_by_ts: dict[str, float] = {}
    for metric_name in ("VolumeReadOps", "VolumeWriteOps"):
        resp = cw_client.get_metric_statistics(
            Namespace="AWS/EBS",
            MetricName=metric_name,
            Dimensions=[{"Name": "VolumeId", "Value": volume_id}],
            StartTime=start_dt.isoformat(),
            EndTime=end_dt.isoformat(),
            Period=period,
            Statistics=["Sum"],
        )
        for dp in resp.get("Datapoints", []):
            key = dp["Timestamp"].isoformat()
            ops_by_ts[key] = ops_by_ts.get(key, 0.0) + float(dp.get("Sum", 0.0))

    if not ops_by_ts:
        return None, None
    max_iops = round(max(ops_by_ts.values()) / period, 1)
    avg_daily_ops = round(sum(ops_by_ts.values()) / max(1, window_days), 1)
    return max_iops, avg_daily_ops


def _fetch_live_volumes(
    access_key_id: Optional[str],
    secret_access_key: Optional[str],
    region_name: Optional[str],
    window_days: int = 30,
) -> list[dict]:
    sess = _readonly_session(access_key_id, secret_access_key, region_name)
    ec2 = sess.client("ec2")
    cw = sess.client("cloudwatch")
    resp = ec2.describe_volumes()
    out: list[dict] = []
    for vol in resp.get("Volumes", []):
        tags = {t["Key"]: t["Value"] for t in vol.get("Tags", [])}
        attachments = vol.get("Attachments") or []
        vtype = vol.get("VolumeType", "gp2").lower()
        max_iops, avg_daily_ops = None, None
        if vtype in ("io1", "io2", "st1"):
            try:
                max_iops, avg_daily_ops = _fetch_volume_iops_metrics(cw, vol["VolumeId"], window_days)
            except Exception:
                max_iops, avg_daily_ops = None, None
        out.append(
            {
                "volume_id": vol["VolumeId"],
                "volume_type": vtype,
                "size_gb": int(vol.get("Size", 0)),
                "state": vol.get("State", "unknown"),
                "attached_instance_id": attachments[0]["InstanceId"] if attachments else None,
                "encrypted": bool(vol.get("Encrypted", False)),
                "max_observed_iops": max_iops,
                "avg_daily_ops": avg_daily_ops,
                "tags": tags,
            }
        )
    return out


def _run_storage_analysis(req: Optional[RunRequest] = None) -> dict:
    source = (req.data_source if req else "fixture").lower()
    window_days = int(req.window_days) if req else 30
    if source == "aws":
        aws_cfg = req.aws if req and req.aws else None
        volumes = _fetch_live_volumes(
            aws_cfg.access_key_id if aws_cfg else None,
            aws_cfg.secret_access_key if aws_cfg else None,
            aws_cfg.region if aws_cfg else None,
            window_days=window_days,
        )
    else:
        volumes = load_fixture_volumes()
    return analyze_volumes(volumes, data_source=source)


def build_router(require_manager: Callable) -> APIRouter:
    router = APIRouter(tags=["storage-optimizer"])

    @router.get("/storage-opt")
    def get_storage_opt(_: str = Depends(require_manager)) -> dict:
        return _run_storage_analysis()

    @router.post("/storage-opt")
    def post_storage_opt(
        req: RunRequest | None = Body(default=None),
        _: str = Depends(require_manager),
    ) -> dict:
        return _run_storage_analysis(req)

    @router.get("/storage-opt/panel.js")
    def get_panel_js() -> Response:
        return Response(
            content=PANEL_JS_PATH.read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    return router
