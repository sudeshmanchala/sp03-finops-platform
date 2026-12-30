"""FastAPI router for the isolated AWS Waste Scanner (EIP, Snapshots, LB, RDS)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from fastapi import APIRouter, Body, Depends
from fastapi.responses import Response

from app.schemas import RunRequest
from app.waste_scan.engine import analyze_waste, load_fixture_waste
from mcp_servers.readonly_mcp import _readonly_session

PANEL_JS_PATH = Path(__file__).parent / "panel.js"


def _fetch_live_waste(
    access_key_id: Optional[str],
    secret_access_key: Optional[str],
    region_name: Optional[str],
    window_days: int = 30,
) -> dict:
    sess = _readonly_session(access_key_id, secret_access_key, region_name)
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=max(1, window_days))
    warnings: list[str] = []

    eips: list[dict] = []
    snaps: list[dict] = []
    lbs: list[dict] = []
    rds_list: list[dict] = []

    # 1. Elastic IPs
    try:
        ec2 = sess.client("ec2")
        for addr in ec2.describe_addresses().get("Addresses", []):
            tags = {t["Key"]: t["Value"] for t in addr.get("Tags", [])}
            eips.append(
                {
                    "resource_id": addr.get("AllocationId") or addr.get("PublicIp", "unknown"),
                    "public_ip": addr.get("PublicIp", ""),
                    "associated": bool(addr.get("AssociationId")),
                    "tags": tags,
                }
            )
    except Exception as exc:
        warnings.append(f"EIP scan skipped: {exc}")

    # 2. EBS Snapshots
    try:
        ec2 = sess.client("ec2")
        for s in ec2.describe_snapshots(OwnerIds=["self"]).get("Snapshots", []):
            tags = {t["Key"]: t["Value"] for t in s.get("Tags", [])}
            age_days = max(0, (now - s["StartTime"]).days) if s.get("StartTime") else 0
            snaps.append(
                {
                    "resource_id": s["SnapshotId"],
                    "size_gb": int(s.get("VolumeSize", 0)),
                    "age_days": age_days,
                    "tags": tags,
                }
            )
    except Exception as exc:
        warnings.append(f"Snapshot scan skipped: {exc}")

    # 3. Load Balancers (ALB / NLB)
    try:
        elbv2 = sess.client("elbv2")
        for lb in elbv2.describe_load_balancers().get("LoadBalancers", []):
            arn = lb["LoadBalancerArn"]
            target_count = 0
            for tg in elbv2.describe_target_groups(LoadBalancerArn=arn).get("TargetGroups", []):
                th = elbv2.describe_target_health(TargetGroupArn=tg["TargetGroupArn"]).get("TargetHealthDescriptions", [])
                target_count += len(th)
            tags = {}
            try:
                t_resp = elbv2.describe_tags(ResourceArns=[arn]).get("TagDescriptions", [])
                if t_resp:
                    tags = {t["Key"]: t["Value"] for t in t_resp[0].get("Tags", [])}
            except Exception:
                pass
            lbs.append(
                {
                    "resource_id": lb["LoadBalancerName"],
                    "lb_type": lb.get("Type", "application"),
                    "target_count": target_count,
                    "tags": tags,
                }
            )
    except Exception as exc:
        warnings.append(f"Load Balancer scan skipped: {exc}")

    # 4. RDS Databases + CloudWatch metrics
    try:
        rds = sess.client("rds")
        cw = sess.client("cloudwatch")
        for db in rds.describe_db_instances().get("DBInstances", []):
            db_id = db["DBInstanceIdentifier"]
            tags = {t["Key"]: t["Value"] for t in db.get("TagList", [])}
            cpu_avg = None
            max_conns = None
            try:
                c_resp = cw.get_metric_statistics(
                    Namespace="AWS/RDS",
                    MetricName="CPUUtilization",
                    Dimensions=[{"Name": "DBInstanceIdentifier", "Value": db_id}],
                    StartTime=start.isoformat(),
                    EndTime=now.isoformat(),
                    Period=86400,
                    Statistics=["Average"],
                )
                c_vals = [float(dp["Average"]) for dp in c_resp.get("Datapoints", [])]
                if c_vals:
                    cpu_avg = round(sum(c_vals) / len(c_vals), 2)
                k_resp = cw.get_metric_statistics(
                    Namespace="AWS/RDS",
                    MetricName="DatabaseConnections",
                    Dimensions=[{"Name": "DBInstanceIdentifier", "Value": db_id}],
                    StartTime=start.isoformat(),
                    EndTime=now.isoformat(),
                    Period=86400,
                    Statistics=["Maximum"],
                )
                k_vals = [int(dp["Maximum"]) for dp in k_resp.get("Datapoints", [])]
                if k_vals:
                    max_conns = max(k_vals)
            except Exception:
                pass
            rds_list.append(
                {
                    "resource_id": db_id,
                    "db_class": db.get("DBInstanceClass", "db.t3.medium"),
                    "engine": db.get("Engine", "postgres"),
                    "state": db.get("DBInstanceStatus", "unknown"),
                    "cpu_avg_pct": cpu_avg,
                    "max_connections": max_conns,
                    "tags": tags,
                }
            )
    except Exception as exc:
        warnings.append(f"RDS scan skipped: {exc}")

    return {
        "elastic_ips": eips,
        "snapshots": snaps,
        "load_balancers": lbs,
        "rds_instances": rds_list,
        "warnings": warnings,
    }


def _run_waste_scan(req: Optional[RunRequest] = None) -> dict:
    source = (req.data_source if req else "fixture").lower()
    window_days = int(req.window_days) if req else 30
    warnings: list[str] = []
    if source == "aws":
        aws_cfg = req.aws if req and req.aws else None
        payload = _fetch_live_waste(
            aws_cfg.access_key_id if aws_cfg else None,
            aws_cfg.secret_access_key if aws_cfg else None,
            aws_cfg.region if aws_cfg else None,
            window_days=window_days,
        )
        warnings = payload.pop("warnings", [])
    else:
        payload = load_fixture_waste()
    report = analyze_waste(payload, data_source=source)
    report["window_days"] = window_days
    report["warnings"] = warnings
    return report


def build_router(require_manager: Callable) -> APIRouter:
    router = APIRouter(tags=["waste-scanner"])

    @router.get("/waste-scan")
    def get_waste_scan(_: str = Depends(require_manager)) -> dict:
        return _run_waste_scan()

    @router.post("/waste-scan")
    def post_waste_scan(
        req: RunRequest | None = Body(default=None),
        _: str = Depends(require_manager),
    ) -> dict:
        return _run_waste_scan(req)

    @router.get("/waste-scan/panel.js")
    def get_panel_js() -> Response:
        return Response(
            content=PANEL_JS_PATH.read_text(encoding="utf-8"),
            media_type="application/javascript",
        )

    return router
