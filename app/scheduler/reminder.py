"""Background reminder trigger worker for scheduled EC2 off-hours stops."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional

from app.auth.store import AuthStore
from app.config import settings
from app.scheduler.notifier import send_manager_notification
from app.scheduler.store import ScheduleDecisionStore

TRIGGER_LOGS: list[dict[str, Any]] = []


def check_and_fire_triggers(
    store: ScheduleDecisionStore,
    now_utc: Optional[datetime] = None,
    auth_store: Optional[AuthStore] = None,
) -> list[dict[str, Any]]:
    """Fire one reminder email per due instance per UTC day (idempotent)."""
    now = now_utc or datetime.now(timezone.utc)
    hhmm = now.strftime("%H:%M")
    today_str = now.strftime("%Y-%m-%d")

    fired: list[dict[str, Any]] = []
    for row in store.list_enabled_triggers():
        if row.get("trigger_time_utc") != hhmm:
            continue
        if row.get("last_notified_date") == today_str:
            continue

        owner_id = row["owner_id"]
        recipient = owner_id if "@" in owner_id else settings.manager_email
        user_resend_key = auth_store.get_resend_api_key(owner_id) if (auth_store and "@" in owner_id) else None
        result = send_manager_notification(
            planned=[row],
            recipient=recipient,
            requested_by="SP-03 Automatic Trigger",
            resend_api_key=user_resend_key,
        )
        store.mark_notified(owner_id, row["instance_id"], today_str)
        log_entry = {
            "timestamp_utc": now.isoformat(),
            "instance_id": row["instance_id"],
            "owner_id": owner_id,
            "recipient": recipient or "(not configured)",
            "trigger_time_utc": hhmm,
            "mode": result["mode"],
            "sent": result["sent"],
            "subject": result["subject"],
            "note": result.get("note", ""),
        }
        TRIGGER_LOGS.append(log_entry)
        fired.append(log_entry)
    return fired


async def reminder_loop(
    store: ScheduleDecisionStore,
    interval_seconds: int = 30,
    auth_store: Optional[AuthStore] = None,
) -> None:
    """Poll saved triggers in the background while FastAPI is running."""
    while True:
        try:
            check_and_fire_triggers(store, auth_store=auth_store)
        except Exception:
            pass
        await asyncio.sleep(interval_seconds)
