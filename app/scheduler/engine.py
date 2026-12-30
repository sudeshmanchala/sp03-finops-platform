"""Deterministic EC2 off-hours scheduling advisor (plain Python, no LLM, advice-only).

Analyzes 24-hour average CPU profiles (00:00–23:00 UTC) to identify typical
active vs. idle windows and compute projected off-hours stop savings.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from app.rightsizing.engine import DEFAULT_CATALOG_PATH, load_json

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_PROFILES_PATH = BASE_DIR / "fixtures" / "scheduler" / "hourly_profiles.json"

ACTIVE_CPU_THRESHOLD_PCT = 10.0
DAYS_PER_MONTH = 30.0


def _longest_contiguous_range(hours: list[int]) -> tuple[int, int]:
    """Return (start_hour, end_hour_exclusive) handling midnight wrap-around."""
    hset = set(hours)
    doubled = [h % 24 for h in range(48) if (h % 24) in hset]
    if not doubled:
        return (0, 0)
    best_start, best_len = 0, 0
    cur_start, cur_len = None, 0
    for h in range(48):
        if (h % 24) in hset:
            if cur_start is None:
                cur_start, cur_len = h, 1
            else:
                cur_len += 1
            if cur_len > best_len and cur_len <= 24:
                best_start, best_len = cur_start, cur_len
        else:
            cur_start, cur_len = None, 0
    return (best_start % 24, (best_start + best_len) % 24)


def _format_window(hours: list[int]) -> str:
    if not hours:
        return "None"
    if len(hours) == 24:
        return "00:00–24:00 UTC"
    start, end = _longest_contiguous_range(hours)
    return f"{start:02d}:00–{end:02d}:00 UTC"


def _format_off_window(active_hours: list[int]) -> str:
    if not active_hours:
        return "00:00–24:00 UTC"
    if len(active_hours) == 24:
        return "None"
    active_set = set(active_hours)
    idle_hours = [h for h in range(24) if h not in active_set]
    start, end = _longest_contiguous_range(idle_hours)
    return f"{start:02d}:00–{end:02d}:00 UTC"


def evaluate_schedule(
    instance: dict[str, Any],
    hourly_cpu: Optional[list[Optional[float]]],
    catalog: dict[str, Any],
    window_override: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Evaluate one EC2 instance's 24-hour CPU profile for off-hours scheduling."""
    types = catalog.get("instance_types", {})
    currency = catalog.get("currency", "USD")

    iid = instance["resource_id"]
    itype = instance.get("instance_type", "unknown")
    state = str(instance.get("state", "unknown")).lower()
    tags = instance.get("tags") or {}
    env = str(tags.get("env", "")).strip()
    owner = tags.get("owner")
    protected = str(tags.get("protected", "")).lower() == "true" or env.lower() == "prod"

    spec = types.get(itype)
    hourly_price = float(spec["hourly_price"]) if spec else 0.0
    cost_24x7 = round(hourly_price * 24.0 * DAYS_PER_MONTH, 2) if spec else 0.0

    def _row(
        status: str,
        reason: str,
        active_hours: list[int] | None = None,
        scheduled_cost: float | None = None,
        saving: float = 0.0,
        saving_pct: float = 0.0,
    ) -> dict[str, Any]:
        ah = active_hours or []
        idle_count = 24 - len(ah) if hourly_cpu and len(hourly_cpu) == 24 else 0
        return {
            "instance_id": iid,
            "instance_type": itype,
            "state": state,
            "env": env or None,
            "owner": owner,
            "status": status,
            "reason": reason,
            "active_hours": ah,
            "active_hours_per_day": len(ah) if hourly_cpu and len(hourly_cpu) == 24 else None,
            "idle_hours_per_day": idle_count if hourly_cpu and len(hourly_cpu) == 24 else None,
            "active_window": (window_override or {}).get("active_window") or (_format_window(ah) if hourly_cpu and len(hourly_cpu) == 24 else "—"),
            "off_window": (window_override or {}).get("off_window") or (_format_off_window(ah) if hourly_cpu and len(hourly_cpu) == 24 else "—"),
            "hourly_cpu": hourly_cpu if hourly_cpu and len(hourly_cpu) == 24 else [],
            "current_monthly_cost": cost_24x7,
            "scheduled_monthly_cost": scheduled_cost if scheduled_cost is not None else cost_24x7,
            "projected_monthly_saving": saving,
            "saving_pct": saving_pct,
            "currency": currency,
        }

    if state != "running":
        return _row("not_eligible", f"Instance is '{state}', not running.")

    if protected or env.lower() == "prod":
        return _row("not_eligible", "Protected production instance (env=prod or protected=true); never auto-scheduled.")

    if not owner or str(owner).strip().lower() in ("", "unknown"):
        return _row("not_eligible", "Missing resource owner; assign an owner before scheduling.")

    if not hourly_cpu or len(hourly_cpu) != 24 or any(v is None for v in hourly_cpu):
        return _row("insufficient_data", "Incomplete 24-hour CloudWatch CPU profile.")

    active_hours = [h for h, cpu in enumerate(hourly_cpu) if float(cpu) >= ACTIVE_CPU_THRESHOLD_PCT]
    idle_hours = 24 - len(active_hours)

    if len(active_hours) == 0:
        return _row(
            "idle_all_day",
            "Active 0 hrs/day (CPU < 10% all 24 hours); use the stop flow instead of scheduling.",
            active_hours=active_hours,
        )

    if idle_hours == 0:
        return _row(
            "always_active",
            "Active all 24 hours/day (CPU >= 10%); keep running 24/7.",
            active_hours=active_hours,
        )

    scheduled_cost = round(hourly_price * len(active_hours) * DAYS_PER_MONTH, 2) if spec else 0.0
    saving = round(max(0.0, cost_24x7 - scheduled_cost), 2) if spec else 0.0
    saving_pct = round((idle_hours / 24.0) * 100.0, 1)

    active_label = (window_override or {}).get("active_window") or _format_window(active_hours)
    return _row(
        "schedule_recommended",
        f"Active {active_label} ({len(active_hours)}h/day). Stop during off-hours ({idle_hours}h/day) to save ~{saving_pct}%.",
        active_hours=active_hours,
        scheduled_cost=scheduled_cost,
        saving=saving,
        saving_pct=saving_pct,
    )


def analyze_schedules(
    inventory: list[dict[str, Any]],
    profiles_by_id: dict[str, list[Optional[float]]],
    data_source: str = "fixture",
    catalog_path: Optional[Path] = None,
    window_overrides: Optional[dict[str, dict[str, str]]] = None,
) -> dict[str, Any]:
    catalog = load_json(catalog_path or DEFAULT_CATALOG_PATH)
    overrides = window_overrides if window_overrides is not None else (load_fixture_window_overrides() if data_source == "fixture" else {})
    rows = [
        evaluate_schedule(item, profiles_by_id.get(item["resource_id"]), catalog, window_override=overrides.get(item["resource_id"]))
        for item in inventory
        if item.get("resource_type") == "compute"
    ]
    total_saving = round(sum(r["projected_monthly_saving"] for r in rows), 2)
    counts = {
        "schedule_recommended": sum(1 for r in rows if r["status"] == "schedule_recommended"),
        "always_active": sum(1 for r in rows if r["status"] == "always_active"),
        "idle_all_day": sum(1 for r in rows if r["status"] == "idle_all_day"),
        "not_eligible": sum(1 for r in rows if r["status"] == "not_eligible"),
        "insufficient_data": sum(1 for r in rows if r["status"] == "insufficient_data"),
    }
    return {
        "label": "Projected, advice only",
        "advice_only": True,
        "data_source": data_source,
        "threshold_cpu_pct": ACTIVE_CPU_THRESHOLD_PCT,
        "currency": catalog.get("currency", "USD"),
        "summary": {
            "total_instances": len(rows),
            "counts": counts,
            "total_projected_monthly_saving": total_saving,
        },
        "instances": rows,
    }


def load_fixture_profiles(path: Optional[Path] = None) -> dict[str, list[Optional[float]]]:
    data = json.loads((path or DEFAULT_PROFILES_PATH).read_text(encoding="utf-8"))
    return data.get("profiles", {})


def load_fixture_window_overrides(path: Optional[Path] = None) -> dict[str, dict[str, str]]:
    data = json.loads((path or DEFAULT_PROFILES_PATH).read_text(encoding="utf-8"))
    return data.get("window_overrides", {})
