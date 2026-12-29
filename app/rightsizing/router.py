"""FastAPI router for the SP-03 EC2 Rightsizing Advisor."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from app.rightsizing.engine import analyze_rightsizing

PANEL_JS_PATH = Path(__file__).parent / "panel.js"


def build_router(require_manager: Callable) -> APIRouter:
    """Build the rightsizing router using the existing auth dependency (avoids circular import)."""
    router = APIRouter(tags=["rightsizing"])

    @router.get("/rightsizing")
    def get_rightsizing(_: str = Depends(require_manager)) -> dict:
        return analyze_rightsizing()

    @router.get("/rightsizing/panel.js")
    def get_panel_js() -> Response:
        return Response(
            content=PANEL_JS_PATH.read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    return router
