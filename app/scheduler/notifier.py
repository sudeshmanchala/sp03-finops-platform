"""Manager email notification helper (Resend API -> SMTP -> safe dry-run)."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage
from typing import Any

import httpx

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
    resend_api_key: str | None = None,
) -> dict[str, Any]:
    subject, body = compose_schedule_email(planned, recipient, requested_by)
    to_addr = (recipient or settings.manager_email or "").strip()
    active_resend_key = (resend_api_key or settings.resend_api_key or "").strip()

    # 1. Preferred: Resend API (per-user key first, then server .env key)
    if active_resend_key and to_addr:
        resp = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {active_resend_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": settings.resend_from or "onboarding@resend.dev",
                "to": [to_addr],
                "subject": subject,
                "text": body,
            },
            timeout=15.0,
        )
        if resp.status_code in (200, 201):
            email_id = resp.json().get("id", "")
            return {
                "mode": "resend",
                "sent": True,
                "recipient": to_addr,
                "subject": subject,
                "body": body,
                "note": f"Email sent via Resend (id={email_id}).",
            }
        return {
            "mode": "resend",
            "sent": False,
            "recipient": to_addr,
            "subject": subject,
            "body": body,
            "note": f"Resend returned HTTP {resp.status_code}: {resp.text}",
        }

    # 2. Fallback: SMTP
    smtp_ready = bool(settings.smtp_host and settings.smtp_user and settings.smtp_password and to_addr)
    if smtp_ready:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = settings.smtp_user
        msg["To"] = to_addr
        msg.set_content(body)

        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)

        return {
            "mode": "smtp",
            "sent": True,
            "recipient": to_addr,
            "subject": subject,
            "body": body,
            "note": f"Email sent to {to_addr} via {settings.smtp_host}.",
        }

    # 3. Safe dry-run fallback
    return {
        "mode": "dry_run",
        "sent": False,
        "recipient": to_addr or "(not configured)",
        "subject": subject,
        "body": body,
        "note": "No email provider configured in .env; generated safe dry-run email preview.",
    }
