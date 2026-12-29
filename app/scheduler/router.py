"""FastAPI router for the SP-03 EC2 Schedule Advisor (fixture + live AWS CloudWatch hourly)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Callable, Optional

from fastapi import APIRouter, Body, Depends
from fastapi.responses import Response

from app.scheduler.engine import analyze_schedules, load_fixture_profiles
from app.schemas import RunRequest
from mcp_servers.readonly_mcp import _readonly_session, get_inventory_resources

PANEL_JS_PATH = Path(__file__).parent / "panel.js"


def _fetch_live_hourly_profile(
    resource_id: str,
    window_days: int,
    access_key_id: Optional[str],
    secret_access_key: Optional[str],
    region_name: Optional[str],
) -> list[Optional[float]]:
    cw = _readonly_session(access_key_id, secret_access_key, region_name).client("cloudwatch")
    end_dt = date.today()
    start_dt = end_dt - timedelta(days=window_days)
    resp = cw.get_metric_statistics(
        Namespace="AWS/EC2",
        MetricName="CPUUtilization",
        Dimensions=[{"Name": "InstanceId", "Value": resource_id}],
        StartTime=start_dt.isoformat(),
        EndTime=end_dt.isoformat(),
        Period=3600,
        Statistics=["Average"],
    )
    buckets: dict[int, list[float]] = {h: [] for h in range(24)}
    for dp in resp.get("Datapoints", []):
        hour = dp["Timestamp"].hour
        buckets[hour].append(float(dp["Average"]))
    return [round(sum(buckets[h]) / len(buckets[h]), 1) if buckets[h] else None for h in range(24)]


def _run_schedule_analysis(req: Optional[RunRequest] = None) -> dict:
    source = req.data_source if req else "fixture"
    window_days = int(req.window_days) if req else 30
    aws_cfg = req.aws if req and req.aws else None
    ak = aws_cfg.access_key_id if aws_cfg else None
    sk = aws_cfg.secret_access_key if aws_cfg else None
    region = aws_cfg.region if aws_cfg else None

    inventory = get_inventory_resources(
        data_source=source,
        aws_access_key_id=ak,
        aws_secret_access_key=sk,
        region_name=region,
    )
    if source == "aws":
        profiles = {
            item["resource_id"]: _fetch_live_hourly_profile(item["resource_id"], window_days, ak, sk, region)
            for item in inventory
            if item.get("resource_type") == "compute"
        }
    else:
        profiles = load_fixture_profiles()

    result = analyze_schedules(inventory, profiles, data_source=source)
    result["window_days"] = window_days
    if window_days < 30:
        result["label"] = f"Projected from {window_days}d sample, advice only"
    return result


def build_router(require_manager: Callable) -> APIRouter:
    router = APIRouter(tags=["scheduler"])

    @router.get("/scheduler")
    def get_scheduler(_: str = Depends(require_manager)) -> dict:
        return _run_schedule_analysis()

    @router.post("/scheduler")
    def post_scheduler(
        req: RunRequest | None = Body(default=None),
        _: str = Depends(require_manager),
    ) -> dict:
        return _run_schedule_analysis(req)

    @router.get("/scheduler/panel.js")
    def get_panel_js() -> Response:
        return Response(
            content=PANEL_JS_PATH.read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    return router
