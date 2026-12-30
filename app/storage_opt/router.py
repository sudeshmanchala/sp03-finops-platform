"""FastAPI router for the isolated EBS Storage Optimizer (advice-only)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from fastapi import APIRouter, Body, Depends
from fastapi.responses import Response

from app.schemas import RunRequest
from app.storage_opt.engine import analyze_volumes, load_fixture_volumes
from mcp_servers.readonly_mcp import _readonly_session

PANEL_JS_PATH = Path(__file__).parent / "panel.js"


def _fetch_live_volumes(
    access_key_id: Optional[str],
    secret_access_key: Optional[str],
    region_name: Optional[str],
) -> list[dict]:
    ec2 = _readonly_session(access_key_id, secret_access_key, region_name).client("ec2")
    resp = ec2.describe_volumes()
    out: list[dict] = []
    for vol in resp.get("Volumes", []):
        tags = {t["Key"]: t["Value"] for t in vol.get("Tags", [])}
        attachments = vol.get("Attachments") or []
        out.append(
            {
                "volume_id": vol["VolumeId"],
                "volume_type": vol.get("VolumeType", "gp2"),
                "size_gb": int(vol.get("Size", 0)),
                "state": vol.get("State", "unknown"),
                "attached_instance_id": attachments[0]["InstanceId"] if attachments else None,
                "encrypted": bool(vol.get("Encrypted", False)),
                "tags": tags,
            }
        )
    return out


def _run_storage_analysis(req: Optional[RunRequest] = None) -> dict:
    source = (req.data_source if req else "fixture").lower()
    if source == "aws":
        aws_cfg = req.aws if req and req.aws else None
        volumes = _fetch_live_volumes(
            aws_cfg.access_key_id if aws_cfg else None,
            aws_cfg.secret_access_key if aws_cfg else None,
            aws_cfg.region if aws_cfg else None,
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
