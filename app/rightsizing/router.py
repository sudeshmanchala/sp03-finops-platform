"""FastAPI router for the SP-03 EC2 Rightsizing Advisor (unified fixture + live AWS)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from fastapi import APIRouter, Body, Depends
from fastapi.responses import Response

from app.rightsizing.engine import analyze_from_inventory_and_utilization
from app.schemas import RunRequest
from mcp_servers.readonly_mcp import get_inventory_resources, get_utilization_metrics

PANEL_JS_PATH = Path(__file__).parent / "panel.js"


def _run_unified_analysis(req: Optional[RunRequest] = None) -> dict:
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
    utilization = []
    if source == "aws":
        for item in inventory:
            if item.get("resource_type") == "compute":
                utilization.extend(
                    get_utilization_metrics(
                        resource_id=item["resource_id"],
                        days=window_days,
                        data_source="aws",
                        aws_access_key_id=ak,
                        aws_secret_access_key=sk,
                        region_name=region,
                    )
                )
    else:
        utilization = get_utilization_metrics(days=window_days, data_source="fixture")

    return analyze_from_inventory_and_utilization(inventory, utilization, data_source=source, window_days=window_days)


def build_router(require_manager: Callable) -> APIRouter:
    """Build the rightsizing router using the existing auth dependency (avoids circular import)."""
    router = APIRouter(tags=["rightsizing"])

    @router.get("/rightsizing")
    def get_rightsizing(_: str = Depends(require_manager)) -> dict:
        return _run_unified_analysis()

    @router.post("/rightsizing")
    def post_rightsizing(
        req: RunRequest | None = Body(default=None),
        _: str = Depends(require_manager),
    ) -> dict:
        return _run_unified_analysis(req)

    @router.get("/rightsizing/panel.js")
    def get_panel_js() -> Response:
        return Response(
            content=PANEL_JS_PATH.read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    return router
