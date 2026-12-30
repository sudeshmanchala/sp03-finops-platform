"""FastAPI router for the SP-03 EC2 Schedule Advisor, saved decisions, and manager email."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from app.auth.store import AuthStore, mask_api_key
from app.config import settings
from app.scheduler.engine import analyze_schedules, load_fixture_profiles
from app.scheduler.notifier import send_manager_notification
from app.scheduler.reminder import TRIGGER_LOGS
from app.scheduler.store import ScheduleDecisionStore
from app.schemas import RunRequest
from mcp_servers.readonly_mcp import _readonly_session, get_inventory_resources

PANEL_JS_PATH = Path(__file__).parent / "panel.js"


class ScheduleDecisionRequest(BaseModel):
    instance_id: str
    decision: Literal["plan", "keep"]
    instance_type: str = "unknown"
    env: Optional[str] = None
    owner: Optional[str] = None
    active_window: str = "—"
    off_window: str = "—"
    projected_monthly_saving: float = 0.0


class NotifyManagerRequest(BaseModel):
    recipient: Optional[str] = None


class SetTriggerRequest(BaseModel):
    enabled: bool = True
    trigger_time: str  # HH:MM (converted to UTC if tz == "IST")
    tz: Literal["IST", "UTC"] = "IST"


class EmailConfigRequest(BaseModel):
    resend_api_key: str


_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_OFF_WINDOW_START_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)\s*[–-]\s*([01]\d|2[0-3]):([0-5]\d)\s*UTC$", re.IGNORECASE)


def _extract_off_window_start_utc(off_window: str) -> Optional[str]:
    m = _OFF_WINDOW_START_RE.match((off_window or "").strip())
    if not m:
        return None
    return f"{m.group(1)}:{m.group(2)}"


def _to_utc_hhmm(time_str: str, tz: str) -> str:
    m = _TIME_RE.match(time_str.strip())
    if not m:
        raise ValueError("Use 24-hour HH:MM format (e.g., 12:30 or 13:00).")
    hh, mm = int(m.group(1)), int(m.group(2))
    if tz == "IST":
        total = (hh * 60 + mm - 330) % (24 * 60)
        return f"{total // 60:02d}:{total % 60:02d}"
    return f"{hh:02d}:{mm:02d}"


def _fetch_live_hourly_profile(
    resource_id: str,
    window_days: int,
    access_key_id: Optional[str],
    secret_access_key: Optional[str],
    region_name: Optional[str],
) -> list[Optional[float]]:
    cw = _readonly_session(access_key_id, secret_access_key, region_name).client("cloudwatch")
    end_dt = datetime.now(timezone.utc)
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


def build_router(require_manager: Callable, auth_store: Optional[AuthStore] = None) -> APIRouter:
    router = APIRouter(tags=["scheduler"])
    store = ScheduleDecisionStore()

    @router.get("/scheduler")
    def get_scheduler(_: str = Depends(require_manager)) -> dict:
        return _run_schedule_analysis()

    @router.post("/scheduler")
    def post_scheduler(
        req: RunRequest | None = Body(default=None),
        _: str = Depends(require_manager),
    ) -> dict:
        return _run_schedule_analysis(req)

    @router.get("/scheduler/decisions")
    def list_decisions(
        decision: Optional[str] = Query(default=None),
        actor: str = Depends(require_manager),
    ) -> dict:
        items = store.list_all(owner_id=actor, decision=decision)
        planned = [i for i in items if i["decision"] == "plan"]
        recipient_email = actor if "@" in actor else (settings.manager_email or "(not configured)")
        resend_from = (settings.resend_from or "onboarding@resend.dev").strip().lower()
        user_key = auth_store.get_resend_api_key(actor) if (auth_store and "@" in actor) else None
        email_sandbox = bool((not user_key) and settings.resend_api_key and resend_from == "onboarding@resend.dev")
        return {
            "count": len(items),
            "planned_count": len(planned),
            "total_planned_monthly_saving": round(sum(float(i["projected_monthly_saving"]) for i in planned), 2),
            "recipient_email": recipient_email,
            "resend_key_configured": bool(user_key),
            "resend_key_masked": mask_api_key(user_key),
            "email_sandbox": email_sandbox,
            "decisions": items,
        }

    @router.post("/scheduler/email-config")
    def save_email_config(
        req: EmailConfigRequest,
        actor: str = Depends(require_manager),
    ) -> dict:
        if not auth_store or "@" not in actor:
            raise HTTPException(
                status_code=400,
                detail="Please sign in with your email account to configure a personal Resend API key.",
            )
        key = req.resend_api_key.strip()
        if not key.startswith("re_") or len(key) < 10:
            raise HTTPException(
                status_code=400,
                detail="Please paste a valid Resend API key (starts with 're_').",
            )
        ok = auth_store.set_resend_api_key(actor, key)
        if not ok:
            raise HTTPException(status_code=404, detail="Account not found.")
        return {
            "configured": True,
            "masked_key": mask_api_key(key),
            "recipient_email": actor,
            "message": f"Resend API key saved for {actor}. Scheduled EC2 reminders will trigger automatically.",
        }

    @router.delete("/scheduler/email-config")
    def delete_email_config(actor: str = Depends(require_manager)) -> dict:
        if not auth_store or "@" not in actor:
            raise HTTPException(status_code=400, detail="Email account login required.")
        auth_store.set_resend_api_key(actor, None)
        return {"configured": False, "masked_key": None}

    @router.post("/scheduler/decisions")
    def save_decision(
        req: ScheduleDecisionRequest,
        actor: str = Depends(require_manager),
    ) -> dict:
        # Defense in depth: never allow scheduling protected production resources
        if req.decision == "plan" and str(req.env or "").lower() == "prod":
            raise HTTPException(status_code=403, detail="Production instances cannot be scheduled for off-hours stop.")
        payload = req.model_dump()
        payload["owner_id"] = actor
        payload["decided_by"] = actor
        saved = store.upsert(payload)
        if req.decision == "plan":
            auto_utc = _extract_off_window_start_utc(req.off_window)
            if auto_utc:
                store.set_trigger(owner_id=actor, instance_id=req.instance_id, enabled=True, trigger_time_utc=auto_utc)
                saved["trigger_enabled"] = True
                saved["trigger_time_utc"] = auto_utc
        return saved

    @router.delete("/scheduler/decisions/{instance_id}")
    def delete_decision(instance_id: str, actor: str = Depends(require_manager)) -> dict:
        removed = store.delete(owner_id=actor, instance_id=instance_id)
        if not removed:
            raise HTTPException(status_code=404, detail=f"No saved decision for {instance_id}")
        return {"deleted": True, "instance_id": instance_id}

    @router.post("/scheduler/decisions/{instance_id}/trigger")
    def set_decision_trigger(
        instance_id: str,
        req: SetTriggerRequest,
        actor: str = Depends(require_manager),
    ) -> dict:
        try:
            utc_hhmm = _to_utc_hhmm(req.trigger_time, req.tz) if req.enabled else None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ok = store.set_trigger(owner_id=actor, instance_id=instance_id, enabled=req.enabled, trigger_time_utc=utc_hhmm)
        if not ok:
            raise HTTPException(status_code=404, detail=f"No saved decision for {instance_id}")
        return {
            "instance_id": instance_id,
            "trigger_enabled": req.enabled,
            "trigger_time_input": req.trigger_time,
            "tz": req.tz,
            "trigger_time_utc": utc_hhmm,
        }

    @router.get("/scheduler/trigger-logs")
    def get_trigger_logs(actor: str = Depends(require_manager)) -> dict:
        logs = [entry for entry in TRIGGER_LOGS if entry.get("owner_id") == actor]
        return {"count": len(logs), "logs": list(reversed(logs[-50:]))}

    @router.post("/scheduler/notify-manager")
    def notify_manager(
        req: NotifyManagerRequest | None = Body(default=None),
        actor: str = Depends(require_manager),
    ) -> dict:
        planned = store.list_all(owner_id=actor, decision="plan")
        if not planned:
            raise HTTPException(status_code=400, detail="No EC2 instances are currently scheduled (Plan Schedule).")
        default_addr = actor if "@" in actor else settings.manager_email
        recipient = ((req.recipient if req else None) or default_addr or "").strip()
        user_key = auth_store.get_resend_api_key(actor) if (auth_store and "@" in actor) else None
        return send_manager_notification(
            planned=planned,
            recipient=recipient,
            requested_by=actor,
            resend_api_key=user_key,
        )

    @router.get("/scheduler/panel.js")
    def get_panel_js() -> Response:
        return Response(
            content=PANEL_JS_PATH.read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    return router
