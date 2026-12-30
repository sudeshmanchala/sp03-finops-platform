"""Manager email notification helper (real SMTP if configured, safe dry-run otherwise)."""

from __future__ import annotations

import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any

from app.config import settings


def compose_schedule_email(planned: list[dict[str, Any]], recipient: str, requested_by: str) -> tuple[str, str]:
    total_saving = round(sum(float(r.get("projected_monthly_saving", 0.0)) for r in planned), 2)
    subject = f"[SP-03 FinOps] {len(planned)} EC2 Instance(s) Scheduled for Off-Hours Stop (Est. ${total_saving:.2f}/mo)"
    lines = [
        f"Hello Manager,",
        "",
        f"{requested_by} has scheduled the following {len(planned)} lab EC2 instance(s) for off-hours stop:",
        "",
    ]
    for r in planned:
        lines.append(
            f"- {r['instance_id']} ({r.get('instance_type', 'unknown')}, env={r.get('env') or 'missing'}, owner={r.get('owner') or 'missing'})"
            f" | Active: {r.get('active_window', '—')} | Stop Window: {r.get('off_window', '—')}"
            f" | Projected Saving: ${float(r.get('projected_monthly_saving', 0.0)):.2f}/mo"
        )
    lines.extend(
        [
            "",
            f"Total projected monthly saving (advice only until billing confirms): ${total_saving:.2f}/mo",
            f"Generated at (UTC): {datetime.now(timezone.utc).isoformat()}",
            "",
            "Please review and stop/schedule these instances during the indicated off-hours windows.",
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
