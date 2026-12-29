"""Persistence layer for runs, approvals, idempotency keys, and UTC audit logs.

Supports both PostgreSQL (via psycopg, STORAGE_BACKEND=postgres) and SQLite
(STORAGE_BACKEND=sqlite) through the same interface.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from app.config import settings
from app.schemas import ApprovalRecord, AuditEvent, RunReport


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class StateStore:
    """SQLite-backed state store for local dev and isolated unit tests."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or settings.sqlite_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    idempotency_key TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    approval_json TEXT NOT NULL,
                    executed INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp_utc TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    target TEXT,
                    decision TEXT NOT NULL,
                    details_json TEXT NOT NULL
                )
                """
            )

    def save_run(self, report: RunReport) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (run_id, status, report_json, updated_at_utc)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    report_json = excluded.report_json,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (report.run_id, report.status.value, report.model_dump_json(), report.updated_at_utc),
            )

    def get_run(self, run_id: str) -> Optional[RunReport]:
        with self._connect() as conn:
            row = conn.execute("SELECT report_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            return RunReport.model_validate_json(row["report_json"])

    def claim_run_for_execution(self, run_id: str) -> bool:
        """Atomically transition a run from awaiting_approval -> executing. Only one caller wins."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE runs
                SET status = 'executing', updated_at_utc = ?
                WHERE run_id = ? AND status = 'awaiting_approval'
                """,
                (utc_now_iso(), run_id),
            )
            conn.commit()
            return cur.rowcount == 1

    def save_approval(self, approval: ApprovalRecord) -> bool:
        """Persist approval if idempotency_key has not been seen. Returns True if newly inserted."""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT idempotency_key FROM approvals WHERE idempotency_key = ?",
                (approval.idempotency_key,),
            ).fetchone()
            if existing:
                return False
            conn.execute(
                """
                INSERT INTO approvals (idempotency_key, run_id, approval_json, executed)
                VALUES (?, ?, ?, ?)
                """,
                (approval.idempotency_key, approval.run_id, approval.model_dump_json(), int(approval.executed)),
            )
            return True

    def get_approval(self, idempotency_key: str) -> Optional[ApprovalRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT approval_json, executed FROM approvals WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if not row:
                return None
            record = ApprovalRecord.model_validate_json(row["approval_json"])
            record.executed = bool(row["executed"])
            return record

    def mark_approval_executed(self, idempotency_key: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE approvals SET executed = 1 WHERE idempotency_key = ?",
                (idempotency_key,),
            )

    def log_audit(self, event: AuditEvent) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_events (timestamp_utc, run_id, actor, event_type, target, decision, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.timestamp_utc,
                    event.run_id,
                    event.actor,
                    event.event_type,
                    event.target,
                    event.decision,
                    json.dumps(event.details),
                ),
            )

    def get_audit_events(self, run_id: str) -> list[AuditEvent]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_events WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
            return [
                AuditEvent(
                    timestamp_utc=r["timestamp_utc"],
                    run_id=r["run_id"],
                    actor=r["actor"],
                    event_type=r["event_type"],
                    target=r["target"],
                    decision=r["decision"],
                    details=json.loads(r["details_json"]),
                )
                for r in rows
            ]


class PostgresStateStore:
    """PostgreSQL-backed state store for production-aligned deployments (Docker Compose)."""

    def __init__(self, database_url: Optional[str] = None) -> None:
        import psycopg

        self._psycopg = psycopg
        self.database_url = database_url or settings.database_url
        self._init_schema()

    def _connect(self):
        return self._psycopg.connect(self.database_url)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS runs (
                        run_id TEXT PRIMARY KEY,
                        status TEXT NOT NULL,
                        report_json JSONB NOT NULL,
                        updated_at_utc TEXT NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS approvals (
                        idempotency_key TEXT PRIMARY KEY,
                        run_id TEXT NOT NULL,
                        approval_json JSONB NOT NULL,
                        executed BOOLEAN NOT NULL DEFAULT FALSE
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_events (
                        id BIGSERIAL PRIMARY KEY,
                        timestamp_utc TEXT NOT NULL,
                        run_id TEXT NOT NULL,
                        actor TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        target TEXT,
                        decision TEXT NOT NULL,
                        details_json JSONB NOT NULL
                    )
                    """
                )
            conn.commit()

    def save_run(self, report: RunReport) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO runs (run_id, status, report_json, updated_at_utc)
                    VALUES (%s, %s, %s::jsonb, %s)
                    ON CONFLICT (run_id) DO UPDATE SET
                        status = EXCLUDED.status,
                        report_json = EXCLUDED.report_json,
                        updated_at_utc = EXCLUDED.updated_at_utc
                    """,
                    (report.run_id, report.status.value, report.model_dump_json(), report.updated_at_utc),
                )
            conn.commit()

    def get_run(self, run_id: str) -> Optional[RunReport]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT report_json::text FROM runs WHERE run_id = %s", (run_id,))
                row = cur.fetchone()
                if not row:
                    return None
                return RunReport.model_validate_json(row[0])

    def claim_run_for_execution(self, run_id: str) -> bool:
        """Atomically transition a run from awaiting_approval -> executing in PostgreSQL."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE runs
                    SET status = 'executing', updated_at_utc = %s
                    WHERE run_id = %s AND status = 'awaiting_approval'
                    """,
                    (utc_now_iso(), run_id),
                )
                claimed = cur.rowcount == 1
            conn.commit()
            return claimed

    def save_approval(self, approval: ApprovalRecord) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT idempotency_key FROM approvals WHERE idempotency_key = %s",
                    (approval.idempotency_key,),
                )
                if cur.fetchone():
                    return False
                cur.execute(
                    """
                    INSERT INTO approvals (idempotency_key, run_id, approval_json, executed)
                    VALUES (%s, %s, %s::jsonb, %s)
                    """,
                    (approval.idempotency_key, approval.run_id, approval.model_dump_json(), approval.executed),
                )
            conn.commit()
            return True

    def get_approval(self, idempotency_key: str) -> Optional[ApprovalRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT approval_json::text, executed FROM approvals WHERE idempotency_key = %s",
                    (idempotency_key,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                record = ApprovalRecord.model_validate_json(row[0])
                record.executed = bool(row[1])
                return record

    def mark_approval_executed(self, idempotency_key: str) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE approvals SET executed = TRUE WHERE idempotency_key = %s",
                    (idempotency_key,),
                )
            conn.commit()

    def log_audit(self, event: AuditEvent) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_events (timestamp_utc, run_id, actor, event_type, target, decision, details_json)
                    VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (
                        event.timestamp_utc,
                        event.run_id,
                        event.actor,
                        event.event_type,
                        event.target,
                        event.decision,
                        json.dumps(event.details),
                    ),
                )
            conn.commit()

    def get_audit_events(self, run_id: str) -> list[AuditEvent]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT timestamp_utc, run_id, actor, event_type, target, decision, details_json::text
                    FROM audit_events
                    WHERE run_id = %s
                    ORDER BY id ASC
                    """,
                    (run_id,),
                )
                rows = cur.fetchall()
                return [
                    AuditEvent(
                        timestamp_utc=r[0],
                        run_id=r[1],
                        actor=r[2],
                        event_type=r[3],
                        target=r[4],
                        decision=r[5],
                        details=json.loads(r[6]),
                    )
                    for r in rows
                ]


def create_state_store() -> StateStore | PostgresStateStore:
    """Factory that selects Postgres or SQLite based on STORAGE_BACKEND."""
    if settings.storage_backend.lower() == "postgres":
        return PostgresStateStore(settings.database_url)
    return StateStore(settings.sqlite_path)
