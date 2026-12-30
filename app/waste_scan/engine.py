"""Deterministic Waste Scanner engine (plain Python, no LLM, advice-only).

Covers 4 classic AWS bill leaks with identical rules in Fixture and Live AWS:
1. Unassociated Elastic IPs (~$3.60/mo each)
2. Old EBS Snapshots (>90 days, ~$0.05/GB-mo)
3. Idle Load Balancers with 0 registered targets (~$18.00/mo base)
4. Idle non-prod RDS databases (available, avg CPU < 10%, max connections == 0)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_WASTE_PATH = BASE_DIR / "fixtures" / "waste_scan" / "resources.json"

EIP_MONTHLY_USD = 3.60  # $0.005/hr * 720
SNAPSHOT_PER_GB_USD = 0.05
ALB_BASE_MONTHLY_USD = 18.00
OLD_SNAPSHOT_DAYS = 90
RDS_IDLE_CPU_PCT = 10.0

RDS_HOURLY_APPROX: dict[str, float] = {
    "db.t3.micro": 0.017,
    "db.t3.small": 0.034,
    "db.t3.medium": 0.068,
    "db.t3.large": 0.136,
    "db.t4g.micro": 0.016,
    "db.t4g.small": 0.032,
    "db.t4g.medium": 0.065,
    "db.m5.large": 0.171,
    "db.r5.large": 0.24,
    "db.r6g.large": 0.216,
}


def load_fixture_waste(path: Optional[Path] = None) -> dict[str, list[dict[str, Any]]]:
    data = json.loads((path or DEFAULT_WASTE_PATH).read_text(encoding="utf-8"))
    return {
        "elastic_ips": data.get("elastic_ips", []),
        "snapshots": data.get("snapshots", []),
        "load_balancers": data.get("load_balancers", []),
        "rds_instances": data.get("rds_instances", []),
    }


def _meta(tags: dict[str, Any]) -> tuple[Optional[str], Optional[str], bool]:
    env = str(tags.get("env", "")).strip()
    owner = str(tags.get("owner", "")).strip()
    protected = str(tags.get("protected", "")).strip().lower() == "true" or env.lower() == "prod"
    return (env or None), (owner or None), protected


def _item(
    category: str,
    rid: str,
    detail: str,
    env: Optional[str],
    owner: Optional[str],
    status: str,
    metric_summary: str,
    cost: float,
    saving: float,
    recommendation: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "category": category,
        "resource_id": rid,
        "detail": detail,
        "env": env,
        "owner": owner,
        "status": status,
        "metric_summary": metric_summary,
        "current_monthly_cost": round(cost, 2),
        "projected_monthly_saving": round(saving, 2),
        "recommendation": recommendation,
        "reason": reason,
    }


def analyze_waste(payload: dict[str, list[dict[str, Any]]], data_source: str = "fixture") -> dict[str, Any]:
    findings: list[dict[str, Any]] = []

    # 1. Elastic IPs
    for eip in payload.get("elastic_ips", []):
        rid = str(eip["resource_id"])
        env, owner, protected = _meta(eip.get("tags") or {})
        assoc = bool(eip.get("associated", False))
        ip = str(eip.get("public_ip", ""))
        if not assoc:
            if protected:
                findings.append(_item("Elastic IP", rid, ip, env, owner, "manual_review", "Unassociated", EIP_MONTHLY_USD, 0.0, "Manual review (prod)", "Unassociated prod Elastic IP; confirm before releasing."))
            elif not owner or owner.lower() == "unknown":
                findings.append(_item("Elastic IP", rid, ip, env, owner, "missing_owner", "Unassociated", EIP_MONTHLY_USD, 0.0, "Assign owner first", "Unassociated Elastic IP has no owner tag."))
            else:
                findings.append(_item("Elastic IP", rid, ip, env, owner, "waste_found", "Unassociated (0 EC2)", EIP_MONTHLY_USD, EIP_MONTHLY_USD, "Release Elastic IP", "Not attached to any EC2/ENI; billing ~$3.60/mo idle."))
        else:
            findings.append(_item("Elastic IP", rid, ip, env, owner, "optimal", "Associated", EIP_MONTHLY_USD, 0.0, "Keep", "Elastic IP is actively attached."))

    # 2. EBS Snapshots
    for snap in payload.get("snapshots", []):
        rid = str(snap["resource_id"])
        env, owner, protected = _meta(snap.get("tags") or {})
        size_gb = int(snap.get("size_gb", 0))
        age_days = int(snap.get("age_days", 0))
        cost = round(size_gb * SNAPSHOT_PER_GB_USD, 2)
        detail = f"{size_gb} GB · {age_days}d old"
        if age_days > OLD_SNAPSHOT_DAYS:
            if protected:
                findings.append(_item("EBS Snapshot", rid, detail, env, owner, "manual_review", f"Age: {age_days}d (>90d)", cost, 0.0, "Manual review (prod)", "Production snapshot older than 90 days; check retention policy."))
            elif not owner or owner.lower() == "unknown":
                findings.append(_item("EBS Snapshot", rid, detail, env, owner, "missing_owner", f"Age: {age_days}d (>90d)", cost, 0.0, "Assign owner first", "Old snapshot has no owner tag."))
            else:
                findings.append(_item("EBS Snapshot", rid, detail, env, owner, "waste_found", f"Age: {age_days}d (>90d)", cost, cost, "Review & delete snapshot", f"Snapshot is {age_days} days old (>{OLD_SNAPSHOT_DAYS}d threshold). Verify backups before deleting."))
        else:
            findings.append(_item("EBS Snapshot", rid, detail, env, owner, "optimal", f"Age: {age_days}d", cost, 0.0, "Keep", "Snapshot is within the 90-day retention window."))

    # 3. Load Balancers (ALB/NLB)
    for lb in payload.get("load_balancers", []):
        rid = str(lb["resource_id"])
        env, owner, protected = _meta(lb.get("tags") or {})
        ltype = str(lb.get("lb_type", "application"))
        targets = int(lb.get("target_count", 0))
        if targets == 0:
            if protected:
                findings.append(_item("Load Balancer", rid, ltype, env, owner, "manual_review", "0 targets", ALB_BASE_MONTHLY_USD, 0.0, "Manual review (prod)", "Prod load balancer has 0 targets; confirm before deleting."))
            elif not owner or owner.lower() == "unknown":
                findings.append(_item("Load Balancer", rid, ltype, env, owner, "missing_owner", "0 targets", ALB_BASE_MONTHLY_USD, 0.0, "Assign owner first", "Load balancer has 0 targets and no owner tag."))
            else:
                findings.append(_item("Load Balancer", rid, ltype, env, owner, "waste_found", "0 targets", ALB_BASE_MONTHLY_USD, ALB_BASE_MONTHLY_USD, "Delete unused LB", "No registered targets; paying base hourly LB fee for nothing."))
        else:
            findings.append(_item("Load Balancer", rid, ltype, env, owner, "optimal", f"{targets} targets", ALB_BASE_MONTHLY_USD, 0.0, "Keep", f"Load balancer has {targets} registered target(s)."))

    # 4. RDS Databases
    for db in payload.get("rds_instances", []):
        rid = str(db["resource_id"])
        env, owner, protected = _meta(db.get("tags") or {})
        db_class = str(db.get("db_class", "db.t3.medium"))
        engine = str(db.get("engine", "postgres"))
        state = str(db.get("state", "unknown")).lower()
        cpu = db.get("cpu_avg_pct")
        conns = db.get("max_connections")
        hourly = RDS_HOURLY_APPROX.get(db_class, 0.068)
        cost = round(hourly * 720.0, 2)
        detail = f"{db_class} · {engine} ({state})"
        metric_str = f"CPU: {cpu}% · Max conns: {conns}" if (cpu is not None and conns is not None) else "Missing CloudWatch metrics"

        if state != "available":
            findings.append(_item("RDS Database", rid, detail, env, owner, "optimal", metric_str, 0.0, 0.0, "Already stopped", f"RDS instance is '{state}'."))
        elif protected:
            findings.append(_item("RDS Database", rid, detail, env, owner, "manual_review", metric_str, cost, 0.0, "Protected (prod)", "Production RDS database; never auto-stopped."))
        elif not owner or owner.lower() == "unknown":
            findings.append(_item("RDS Database", rid, detail, env, owner, "missing_owner", metric_str, cost, 0.0, "Assign owner first", "RDS database has no owner tag."))
        elif cpu is None or conns is None:
            findings.append(_item("RDS Database", rid, detail, env, owner, "insufficient_data", metric_str, cost, 0.0, "Wait for metrics", "Incomplete CloudWatch CPU/DatabaseConnections data."))
        elif float(cpu) < RDS_IDLE_CPU_PCT and int(conns) == 0:
            findings.append(_item("RDS Database", rid, detail, env, owner, "waste_found", metric_str, cost, cost, "Stop idle non-prod DB", f"Idle non-prod DB (avg CPU {cpu}% < {RDS_IDLE_CPU_PCT}%, 0 connections). Stopping saves compute cost."))
        else:
            findings.append(_item("RDS Database", rid, detail, env, owner, "optimal", metric_str, cost, 0.0, "Keep running", "Database shows active CPU or client connections."))

    counts = {
        "waste_found": sum(1 for r in findings if r["status"] == "waste_found"),
        "manual_review": sum(1 for r in findings if r["status"] == "manual_review"),
        "missing_owner": sum(1 for r in findings if r["status"] == "missing_owner"),
        "insufficient_data": sum(1 for r in findings if r["status"] == "insufficient_data"),
        "optimal": sum(1 for r in findings if r["status"] == "optimal"),
    }
    return {
        "label": "Projected, advice only",
        "advice_only": True,
        "data_source": data_source,
        "currency": "USD",
        "summary": {
            "total_resources": len(findings),
            "counts": counts,
            "total_projected_monthly_saving": round(sum(r["projected_monthly_saving"] for r in findings), 2),
        },
        "resources": findings,
    }
