"""Deterministic EBS Storage Optimizer engine (plain Python, no LLM, advice-only).

Identifies:
1. Unattached ('available') lab volumes -> snapshot + delete candidate (100% saving).
2. Attached gp2 volumes -> gp2 -> gp3 migration (~20% saving, zero downtime).
3. Safety checks for production/protected or unowned volumes (never recommends auto-delete).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_VOLUMES_PATH = BASE_DIR / "fixtures" / "storage_opt" / "volumes.json"

GP3_MAX_IOPS = 16000
ST1_COLD_DAILY_OPS_THRESHOLD = 1000
PRICE_PER_GB_MONTH: dict[str, float] = {
    "gp2": 0.10,
    "gp3": 0.08,
    "io1": 0.125,
    "io2": 0.125,
    "st1": 0.045,
    "sc1": 0.015,
    "standard": 0.05,
}


def load_fixture_volumes(path: Optional[Path] = None) -> list[dict[str, Any]]:
    data = json.loads((path or DEFAULT_VOLUMES_PATH).read_text(encoding="utf-8"))
    return data.get("volumes", [])


def evaluate_volume(vol: dict[str, Any]) -> dict[str, Any]:
    vid = str(vol["volume_id"])
    vtype = str(vol.get("volume_type", "gp2")).lower()
    size_gb = int(vol.get("size_gb", 0))
    state = str(vol.get("state", "unknown")).lower()
    attached_id = vol.get("attached_instance_id")
    encrypted = bool(vol.get("encrypted", False))
    tags = vol.get("tags") or {}
    env = str(tags.get("env", "")).strip()
    owner = str(tags.get("owner", "")).strip()
    protected = str(tags.get("protected", "")).strip().lower() == "true" or env.lower() == "prod"

    unit_rate = PRICE_PER_GB_MONTH.get(vtype, 0.10)
    current_cost = round(size_gb * unit_rate, 2)

    def _row(status: str, recommendation: str, target_type: str, new_cost: float, reason: str) -> dict[str, Any]:
        saving = round(max(0.0, current_cost - new_cost), 2)
        return {
            "volume_id": vid,
            "volume_type": vtype,
            "target_type": target_type,
            "size_gb": size_gb,
            "state": state,
            "attached_instance_id": attached_id,
            "env": env or None,
            "owner": owner or None,
            "encrypted": encrypted,
            "status": status,
            "recommendation": recommendation,
            "current_monthly_cost": current_cost,
            "projected_monthly_cost": round(new_cost, 2),
            "projected_monthly_saving": saving,
            "reason": reason,
        }

    # Rule 1: Missing owner -> must assign owner before any deletion/change
    if not owner or owner.lower() == "unknown":
        return _row(
            "missing_owner",
            "Assign owner first",
            vtype,
            current_cost,
            "Missing owner tag; assign an owner before deleting or migrating this volume.",
        )

    # Rule 2: Unattached lab volume -> snapshot & delete candidate
    if state == "available" and not protected:
        return _row(
            "unattached_delete",
            "Snapshot & delete",
            "deleted",
            0.0,
            f"Unattached {vtype} volume ({size_gb} GB) is billing ${current_cost:.2f}/mo with no EC2 attached. Take a final snapshot before deleting.",
        )

    # Rule 3: Unattached prod/protected volume -> manual review only
    if state == "available" and protected:
        return _row(
            "manual_review",
            "Manual review (prod)",
            vtype,
            current_cost,
            "Unattached production/protected volume; verify with owner before taking action.",
        )

    # Rule 4: Attached gp2 -> gp3 migration (zero downtime, ~20% cheaper)
    if vtype == "gp2":
        gp3_cost = round(size_gb * PRICE_PER_GB_MONTH["gp3"], 2)
        if protected:
            return _row(
                "gp2_to_gp3_review",
                "Plan gp2 -> gp3 (prod)",
                "gp3",
                gp3_cost,
                f"Production gp2 volume can migrate online to gp3 (~20% lower cost, zero downtime). Requires change-window approval.",
            )
        return _row(
            "gp2_to_gp3",
            "Migrate gp2 -> gp3",
            "gp3",
            gp3_cost,
            f"Attached gp2 volume ({size_gb} GB) costs $0.10/GB-mo. Upgrading to gp3 ($0.08/GB-mo) saves 20% with zero downtime.",
        )

    # Rule 5: io1 / io2 -> gp3 check (using observed CloudWatch IOPS vs gp3's 16,000 IOPS ceiling)
    if vtype in ("io1", "io2"):
        obs_iops = vol.get("max_observed_iops")
        if obs_iops is not None and float(obs_iops) <= GP3_MAX_IOPS:
            gp3_cost = round(size_gb * PRICE_PER_GB_MONTH["gp3"], 2)
            status = "io_to_gp3_review" if protected else "io_to_gp3"
            rec = "Plan io -> gp3 (prod)" if protected else f"Migrate {vtype} -> gp3"
            return _row(
                status,
                rec,
                "gp3",
                gp3_cost,
                f"Peak CloudWatch IOPS ({int(obs_iops)}) is within gp3's {GP3_MAX_IOPS:,} IOPS limit. Moving from {vtype} ($0.125/GB-mo) to gp3 ($0.08/GB-mo) reduces cost with zero downtime.",
            )
        return _row(
            "manual_review",
            f"Check {vtype} IOPS in CloudWatch",
            vtype,
            current_cost,
            f"No peak IOPS data or exceeds gp3's {GP3_MAX_IOPS:,} IOPS limit; review VolumeReadOps/VolumeWriteOps in CloudWatch before downgrading.",
        )

    # Rule 6: st1 -> sc1 cold-access check (rarely accessed HDD data)
    if vtype == "st1":
        daily_ops = vol.get("avg_daily_ops")
        if daily_ops is not None and float(daily_ops) < ST1_COLD_DAILY_OPS_THRESHOLD:
            sc1_cost = round(size_gb * PRICE_PER_GB_MONTH["sc1"], 2)
            return _row(
                "st1_to_sc1",
                "Move st1 -> sc1 (cold)",
                "sc1",
                sc1_cost,
                f"Low CloudWatch activity ({int(daily_ops)} avg ops/day < {ST1_COLD_DAILY_OPS_THRESHOLD}). Switching st1 ($0.045/GB-mo) to sc1 ($0.015/GB-mo) saves ~67% (or archive to S3).",
            )

    return _row(
        "optimal",
        "No action needed",
        vtype,
        current_cost,
        f"Volume is attached and already using cost-efficient '{vtype}' storage.",
    )


def analyze_volumes(volumes: list[dict[str, Any]], data_source: str = "fixture") -> dict[str, Any]:
    rows = [evaluate_volume(v) for v in volumes]
    counts = {
        "unattached_delete": sum(1 for r in rows if r["status"] == "unattached_delete"),
        "gp2_to_gp3": sum(1 for r in rows if r["status"] in ("gp2_to_gp3", "gp2_to_gp3_review")),
        "io_to_gp3": sum(1 for r in rows if r["status"] in ("io_to_gp3", "io_to_gp3_review")),
        "st1_to_sc1": sum(1 for r in rows if r["status"] == "st1_to_sc1"),
        "missing_owner": sum(1 for r in rows if r["status"] == "missing_owner"),
        "optimal": sum(1 for r in rows if r["status"] == "optimal"),
        "manual_review": sum(1 for r in rows if r["status"] == "manual_review"),
    }
    total_cost = round(sum(r["current_monthly_cost"] for r in rows), 2)
    total_saving = round(sum(r["projected_monthly_saving"] for r in rows), 2)
    return {
        "label": "Projected, advice only",
        "advice_only": True,
        "data_source": data_source,
        "currency": "USD",
        "summary": {
            "total_volumes": len(rows),
            "counts": counts,
            "total_current_monthly_cost": total_cost,
            "total_projected_monthly_saving": total_saving,
        },
        "volumes": rows,
    }
