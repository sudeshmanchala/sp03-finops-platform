"""Manager email notification helper (real SMTP if configured, safe dry-run otherwise)."""

from __future__ import annotations

import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any

from app.config import settings


def compose_schedule_email(planned: list[dict[str, Any]], recipient: str, requested_by: str) -> tuple[str, str]:
    ids = ", ".join(r["instance_id"] for r in planned)
    subject = f"Scheduled Reminder: Turn off {ids}"
    lines = [
        "Hello,",
        "",
        "This is a scheduled reminder that the following EC2 instance(s) are due to be turned off now:",
        "",
    ]
    for r in planned:
        lines.append(f"- {r['instance_id']} ({r.get('instance_type', 'unknown')})")
    lines.extend(
        [
            "",
            "Please stop the instance(s) if they are no longer in use.",
            "",
            "Regards,",
            "SP-03 FinOps Platform",
        ]
    )
    return subject, "\n".join(lines)


def send_manager_notification(
    planned: list[dict[str, Any]],
    recipient: str,
    requested_by: str,
) -> dict[str, Any]:
    subject, body = compose_schedule_email(planned, recipient, requested_by)
    smtp_ready = bool(settings.smtp_host and settings.smtp_user and settings.smtp_password and recipient)

    if not smtp_ready:
        return {
            "mode": "dry_run",
            "sent": False,
            "recipient": recipient or "(not configured)",
            "subject": subject,
            "body": body,
            "note": "SMTP not configured in .env; generated safe dry-run email preview.",
        }

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_user
    msg["To"] = recipient
    msg.set_content(body)

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)

    return {
        "mode": "smtp",
        "sent": True,
        "recipient": recipient,
        "subject": subject,
        "body": body,
        "note": f"Email sent to {recipient} via {settings.smtp_host}.",
    }
