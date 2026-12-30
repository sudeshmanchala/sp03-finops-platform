"""FastAPI application for SP-03 Multi-Agent Cloud Cost Optimization Platform."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, HTTPException, status
from fastapi.responses import HTMLResponse

from app.auth.router import build_auth_router
from app.auth.store import AuthStore
from app.config import settings
from app.rightsizing.router import build_router
from app.scheduler.reminder import reminder_loop
from app.scheduler.router import build_router as build_scheduler_router
from app.scheduler.store import ScheduleDecisionStore
from app.storage_opt.router import build_router as build_storage_opt_router
from app.waste_scan.router import build_router as build_waste_scan_router
from app.schemas import ApprovalRequest, AuditEvent, RunReport, RunRequest
from app.storage import create_state_store
from app.workflow import FinOpsService


_store = create_state_store()
_service = FinOpsService(store=_store)
_auth_store = AuthStore()


@asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(reminder_loop(ScheduleDecisionStore(), auth_store=_auth_store))
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(
    title="SP-03 Multi-Agent Cloud Cost Optimization Platform",
    version="1.0.0",
    description="Safe, auditable FinOps advisor with deterministic policy gates and scoped AWS lab execution.",
    lifespan=lifespan,
)


def require_manager(
    x_api_key: str = Header(default=""),
    authorization: str = Header(default=""),
) -> str:
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        user = _auth_store.get_user_by_token(token)
        if user:
            return user["email"]
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session token")
    if x_api_key in (settings.api_key_manager, settings.api_key_approver):
        return "approver" if x_api_key == settings.api_key_approver else "manager"
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing credentials")


def require_approver(
    x_api_key: str = Header(default=""),
    authorization: str = Header(default=""),
) -> str:
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        user = _auth_store.get_user_by_token(token)
        if user:
            return user["email"]
    if x_api_key == settings.api_key_approver:
        return "approver"
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Approver role required")


_DASHBOARD_PATH = Path(__file__).parent / "static" / "index.html"


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return _DASHBOARD_PATH.read_text(encoding="utf-8")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "data_source": settings.data_source, "storage_backend": settings.storage_backend}


@app.post("/auth/login")
def login(actor: str = Depends(require_manager)) -> dict[str, str]:
    return {"role": actor, "status": "authenticated"}


@app.post("/runs", response_model=RunReport)
def create_run(
    req: RunRequest | None = Body(default=None),
    actor: str = Depends(require_manager),
) -> RunReport:
    return _service.start_run(actor=actor, request=req)


@app.get("/runs/{run_id}", response_model=RunReport)
def get_run(run_id: str, _: str = Depends(require_manager)) -> RunReport:
    report = _store.get_run(run_id)
    if not report:
        raise HTTPException(status_code=404, detail="Run not found")
    return report


@app.post("/runs/{run_id}/approve", response_model=RunReport)
def approve_run(run_id: str, req: ApprovalRequest, actor: str = Depends(require_approver)) -> RunReport:
    try:
        return _service.approve_and_execute(run_id=run_id, req=req, authenticated_approver=actor)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/runs/{run_id}/audit", response_model=list[AuditEvent])
def get_audit(run_id: str, _: str = Depends(require_manager)) -> list[AuditEvent]:
    return _store.get_audit_events(run_id)


app.include_router(build_auth_router(_auth_store))
app.include_router(build_router(require_manager))
app.include_router(build_scheduler_router(require_manager, auth_store=_auth_store))
app.include_router(build_storage_opt_router(require_manager))
app.include_router(build_waste_scan_router(require_manager))
