"""Deterministic EC2 rightsizing engine (plain Python, no LLM, advice-only).

Applies the 8 ordered decision rules from the SP-03 Rightsizing Specification
and stops at the first matching rule for every instance.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_CATALOG_PATH = BASE_DIR / "fixtures" / "rightsizing" / "catalog.json"
DEFAULT_INSTANCES_PATH = BASE_DIR / "fixtures" / "rightsizing" / "instances.json"

MIN_UNIQUE_DAYS = 27
MAX_PROJECTED_P95_PCT = 70.0
IDLE_CPU_PCT = 10.0
IDLE_MEM_PCT = 20.0
MANUAL_REVIEW_CATEGORIES = {"accelerated", "storage_optimized", "hpc"}

IP_NOTES = {
    "elastic": "Public IP will not change",
    "auto": "Public IP address will change",
    "none": "No public IP",
    "unknown": "Public IP may change",
}


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _unique_complete_days(daily_metrics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep at most one complete record per unique date (both CPU and memory present)."""
    by_date: dict[str, dict[str, Any]] = {}
    for row in daily_metrics:
        day = row.get("date")
        if not day:
            continue
        has_cpu = row.get("cpu_avg_pct") is not None and row.get("cpu_p95_pct") is not None
        has_mem = row.get("mem_avg_pct") is not None and row.get("mem_p95_pct") is not None
        if has_cpu and has_mem and day not in by_date:
            by_date[day] = row
    return list(by_date.values())


def _build_notes(instance: dict[str, Any]) -> list[str]:
    ip_type = str(instance.get("public_ip_type", "unknown")).lower()
    ip_note = IP_NOTES.get(ip_type, IP_NOTES["unknown"])
    notes = [
        "The instance must be stopped, so expect short downtime.",
        ip_note,
    ]
    if int(instance.get("lb_group_size", 1)) >= 2:
        notes.append("If two or more instances sit behind a load balancer, replace one at a time to avoid service downtime.")
    notes.extend(
        [
            "Data on instance store volumes is lost on stop.",
            "Network and disk limits are not checked. Test the application before and after.",
            "To roll back, stop the instance, restore the old type and start it. This causes downtime again.",
        ]
    )
    return notes


def evaluate_instance(
    instance: dict[str, Any],
    catalog: dict[str, Any],
    min_unique_days: int = MIN_UNIQUE_DAYS,
) -> dict[str, Any]:
    """Evaluate a single EC2 instance against the 8 ordered rightsizing rules."""
    types = catalog["instance_types"]
    hours = float(catalog.get("hours_per_month", 720))
    currency = catalog.get("currency", "USD")

    iid = instance["instance_id"]
    current_type = instance["instance_type"]
    spec = types.get(current_type)
    current_cost = round(float(spec["hourly_price"]) * hours, 2) if spec else None

    def _result(
        status: str,
        reason: str,
        suggested_type: Optional[str] = None,
        new_cost: Optional[float] = None,
        saving: Optional[float] = None,
        before: Optional[dict[str, float]] = None,
        after: Optional[dict[str, float]] = None,
        notes: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        return {
            "instance_id": iid,
            "current_type": current_type,
            "suggested_type": suggested_type,
            "status": status,
            "current_monthly_cost": current_cost,
            "new_monthly_cost": new_cost,
            "projected_monthly_saving": saving,
            "currency": currency,
            "reason": reason,
            "before": before,
            "after": after,
            "notes": notes or [],
        }

    # Rule 1: Stopped or Spot
    state = str(instance.get("state", "")).lower()
    purchase = str(instance.get("purchase_option", "on-demand")).lower()
    if state == "stopped" or purchase == "spot":
        why = "stopped" if state == "stopped" else "spot"
        return _result("not_possible", f"Instance is {why}; excluded from rightsizing.")

    # Rule 2: Production, protected, or no owner
    env = str(instance.get("env", "")).lower()
    owner = instance.get("owner")
    protected = bool(instance.get("protected", False))
    if env == "prod" or protected or not owner or str(owner).strip().lower() in ("", "unknown"):
        if env == "prod":
            reason = "Protected production instance (prod); excluded from rightsizing."
        elif protected:
            reason = "Protected instance (protected=true); excluded from rightsizing."
        else:
            reason = "Missing resource owner; excluded until ownership is assigned."
        return _result("not_possible", reason)

    # Rule 3: Accelerated, storage-optimized, HPC, or type not in catalog
    if spec is None or str(spec.get("category", "")).lower() in MANUAL_REVIEW_CATEGORIES:
        cat = spec.get("category") if spec else "unknown"
        return _result("manual_review", f"Instance category '{cat}' requires manual review.")

    # Rule 4: Fewer than required unique dates with both CPU and memory
    valid_days = _unique_complete_days(instance.get("daily_metrics", []))
    if len(valid_days) < min_unique_days:
        return _result(
            "insufficient_data",
            f"Only {len(valid_days)} unique days with complete CPU and memory metrics ({min_unique_days} required).",
        )

    cpu_avg = round(sum(float(d["cpu_avg_pct"]) for d in valid_days) / len(valid_days), 2)
    mem_avg = round(sum(float(d["mem_avg_pct"]) for d in valid_days) / len(valid_days), 2)
    cpu_p95 = round(max(float(d["cpu_p95_pct"]) for d in valid_days), 2)
    mem_p95 = round(max(float(d["mem_p95_pct"]) for d in valid_days), 2)
    before = {
        "cpu_avg_pct": cpu_avg,
        "cpu_p95_pct": cpu_p95,
        "mem_avg_pct": mem_avg,
        "mem_p95_pct": mem_p95,
    }

    # Rule 5: Idle compute
    if cpu_avg < IDLE_CPU_PCT and mem_avg < IDLE_MEM_PCT:
        return _result(
            "not_possible",
            "idle: average CPU < 10% and average memory < 20%; use the existing stop flow.",
            before=before,
        )

    # Rule 6: Find cheaper compatible sizes in same family
    cur_family = spec["family"]
    cur_arch = instance.get("architecture", spec["architecture"])
    cur_root = instance.get("root_device_type", "ebs")
    cur_vols = int(instance.get("attached_volume_count", 1))
    cur_price = float(spec["hourly_price"])
    cur_vcpu = float(spec["vcpu"])
    cur_gib = float(spec["memory_gib"])

    candidates = []
    for type_name, cand in types.items():
        if type_name == current_type:
            continue
        if cand["family"] != cur_family:
            continue
        if cand["architecture"] != cur_arch:
            continue
        if cur_root not in cand.get("supported_root_devices", ["ebs"]):
            continue
        if cur_vols > int(cand.get("volume_limit", 27)):
            continue
        if float(cand["hourly_price"]) >= cur_price:
            continue
        candidates.append((float(cand["hourly_price"]), type_name, cand))

    if not candidates:
        return _result(
            "not_possible",
            "already smallest compatible size in family.",
            before=before,
        )

    # Rule 7 & 8: Fit test from cheapest upwards; pick first passing size
    candidates.sort(key=lambda item: item[0])
    failed_checks: list[str] = []

    for price, cand_name, cand in candidates:
        proj_cpu_avg = round(cpu_avg * cur_vcpu / float(cand["vcpu"]), 2)
        proj_cpu_p95 = round(cpu_p95 * cur_vcpu / float(cand["vcpu"]), 2)
        proj_mem_avg = round(mem_avg * cur_gib / float(cand["memory_gib"]), 2)
        proj_mem_p95 = round(mem_p95 * cur_gib / float(cand["memory_gib"]), 2)

        failures = []
        if proj_cpu_p95 > MAX_PROJECTED_P95_PCT:
            failures.append(f"cpu p95 {proj_cpu_p95}% > {MAX_PROJECTED_P95_PCT:.0f}%")
        if proj_mem_p95 > MAX_PROJECTED_P95_PCT:
            failures.append(f"memory p95 {proj_mem_p95}% > {MAX_PROJECTED_P95_PCT:.0f}%")

        baseline = cand.get("baseline_cpu_pct")
        if cur_family.startswith("t") and baseline is not None and proj_cpu_avg > float(baseline):
            failures.append(f"baseline CPU {proj_cpu_avg}% > {float(baseline):.0f}%")

        if not failures:
            new_cost = round(price * hours, 2)
            saving = round(current_cost - new_cost, 2)
            after = {
                "cpu_avg_pct": proj_cpu_avg,
                "cpu_p95_pct": proj_cpu_p95,
                "mem_avg_pct": proj_mem_avg,
                "mem_p95_pct": proj_mem_p95,
            }
            return _result(
                "possible",
                f"Fits on {cand_name} within 70% p95 and baseline limits.",
                suggested_type=cand_name,
                new_cost=new_cost,
                saving=saving,
                before=before,
                after=after,
                notes=_build_notes(instance),
            )
        failed_checks.append(f"{cand_name}: {', '.join(failures)}")

    return _result(
        "not_possible",
        f"No cheaper size passed fit test ({'; '.join(failed_checks)}).",
        before=before,
    )


def analyze_rightsizing(
    instances_path: Optional[Path] = None,
    catalog_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Evaluate all EC2 instances and return summary counts, total saving, and rows."""
    inst_data = load_json(instances_path or DEFAULT_INSTANCES_PATH)
    catalog = load_json(catalog_path or DEFAULT_CATALOG_PATH)

    results = [evaluate_instance(inst, catalog) for inst in inst_data.get("instances", [])]
    counts = {
        "possible": sum(1 for r in results if r["status"] == "possible"),
        "not_possible": sum(1 for r in results if r["status"] == "not_possible"),
        "insufficient_data": sum(1 for r in results if r["status"] == "insufficient_data"),
        "manual_review": sum(1 for r in results if r["status"] == "manual_review"),
    }
    total_saving = round(
        sum(float(r["projected_monthly_saving"]) for r in results if r["projected_monthly_saving"] is not None),
        2,
    )
    return {
        "label": "Projected, advice only",
        "advice_only": True,
        "currency": catalog.get("currency", "USD"),
        "hours_per_month": catalog.get("hours_per_month", 720),
        "catalog_provenance": catalog.get("provenance", "unknown"),
        "instances_provenance": inst_data.get("provenance", "unknown"),
        "price_note": catalog.get("note", ""),
        "summary": {
            "total_instances": len(results),
            "counts": counts,
            "total_projected_monthly_saving": total_saving,
        },
        "instances": results,
    }


def analyze_from_inventory_and_utilization(
    inventory: list[dict[str, Any]],
    utilization: list[dict[str, Any]],
    data_source: str = "fixture",
    window_days: int = 30,
    catalog_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Evaluate all compute instances from the main pipeline (fixture or live AWS)."""
    import math

    min_days = max(1, math.ceil(window_days * 0.9))
    catalog = load_json(catalog_path or DEFAULT_CATALOG_PATH)

    util_by_id: dict[str, list[dict[str, Any]]] = {}
    for row in utilization:
        rid = row.get("resource_id")
        if not rid:
            continue
        util_by_id.setdefault(rid, []).append(
            {
                "date": row.get("date"),
                "cpu_avg_pct": row.get("cpu_avg_pct"),
                "cpu_p95_pct": row.get("cpu_p95_pct", row.get("cpu_avg_pct")),
                "mem_avg_pct": row.get("mem_avg_pct"),
                "mem_p95_pct": row.get("mem_p95_pct", row.get("mem_avg_pct")),
            }
        )

    instances: list[dict[str, Any]] = []
    for item in inventory:
        if item.get("resource_type") != "compute":
            continue
        tags = item.get("tags") or {}
        env = tags.get("env")
        protected = str(tags.get("protected", "")).lower() == "true" or (str(env or "").lower() == "prod")
        instances.append(
            {
                "instance_id": item["resource_id"],
                "instance_type": item.get("instance_type", "unknown"),
                "state": item.get("state", "unknown"),
                "env": env or "",
                "owner": tags.get("owner"),
                "protected": protected,
                "purchase_option": item.get("purchase_option", "on-demand"),
                "architecture": item.get("architecture", "x86_64"),
                "root_device_type": item.get("root_device_type", "ebs"),
                "attached_volume_count": int(item.get("attached_volume_count", 1)),
                "public_ip_type": item.get("public_ip_type", "unknown"),
                "lb_group_size": int(item.get("lb_group_size", 1)),
                "daily_metrics": util_by_id.get(item["resource_id"], []),
            }
        )

    results = [evaluate_instance(inst, catalog, min_unique_days=min_days) for inst in instances]
    counts = {
        "possible": sum(1 for r in results if r["status"] == "possible"),
        "not_possible": sum(1 for r in results if r["status"] == "not_possible"),
        "insufficient_data": sum(1 for r in results if r["status"] == "insufficient_data"),
        "manual_review": sum(1 for r in results if r["status"] == "manual_review"),
    }
    total_saving = round(
        sum(float(r["projected_monthly_saving"]) for r in results if r["projected_monthly_saving"] is not None),
        2,
    )
    label = "Projected, advice only" if window_days >= 30 else f"Projected from {window_days}d sample, advice only"
    return {
        "label": label,
        "advice_only": True,
        "data_source": data_source,
        "window_days": window_days,
        "min_required_days": min_days,
        "currency": catalog.get("currency", "USD"),
        "hours_per_month": catalog.get("hours_per_month", 720),
        "catalog_provenance": catalog.get("provenance", "unknown"),
        "instances_provenance": "aws-ec2-cloudwatch" if data_source == "aws" else "synthetic-fixture-v2",
        "price_note": catalog.get("note", ""),
        "summary": {
            "total_instances": len(results),
            "counts": counts,
            "total_projected_monthly_saving": total_saving,
        },
        "instances": results,
    }
