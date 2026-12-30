"""Persistence store for EC2 Schedule Advisor decisions with per-user isolation."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import settings


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ScheduleDecisionStore:
    """Stores Plan Schedule / Keep 24/7 choices isolated per owner_id (email or role)."""

    def __init__(self, backend: Optional[str] = None, db_path: Optional[str] = None, database_url: Optional[str] = None) -> None:
        self.backend = (backend or settings.storage_backend).lower()
        self.db_path = db_path or settings.sqlite_path
        self.database_url = database_url or settings.database_url
        self._init_schema()

    def _init_schema(self) -> None:
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS schedule_decisions (
                            owner_id TEXT NOT NULL DEFAULT 'manager',
                            instance_id TEXT NOT NULL,
                            decision TEXT NOT NULL,
                            instance_type TEXT NOT NULL,
                            env TEXT,
                            owner TEXT,
                            active_window TEXT,
                            off_window TEXT,
                            projected_monthly_saving DOUBLE PRECISION NOT NULL DEFAULT 0.0,
                            decided_by TEXT NOT NULL,
                            decided_at_utc TEXT NOT NULL,
                            trigger_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                            trigger_time_utc TEXT,
                            last_notified_date TEXT,
                            PRIMARY KEY (owner_id, instance_id)
                        )
                        """
                    )
                    # Migrate older single-PK table if present
                    cur.execute(
                        """
                        ALTER TABLE schedule_decisions
                        ADD COLUMN IF NOT EXISTS owner_id TEXT NOT NULL DEFAULT 'manager'
                        """
                    )
                    cur.execute("ALTER TABLE schedule_decisions ADD COLUMN IF NOT EXISTS trigger_enabled BOOLEAN NOT NULL DEFAULT FALSE")
                    cur.execute("ALTER TABLE schedule_decisions ADD COLUMN IF NOT EXISTS trigger_time_utc TEXT")
                    cur.execute("ALTER TABLE schedule_decisions ADD COLUMN IF NOT EXISTS last_notified_date TEXT")
                    cur.execute(
                        """
                        DO $$
                        BEGIN
                            IF NOT EXISTS (
                                SELECT 1
                                FROM pg_constraint c
                                JOIN pg_class t ON c.conrelid = t.oid
                                WHERE t.relname = 'schedule_decisions'
                                  AND c.contype = 'p'
                                  AND array_length(c.conkey, 1) = 2
                            ) THEN
                                ALTER TABLE schedule_decisions DROP CONSTRAINT IF EXISTS schedule_decisions_pkey;
                                ALTER TABLE schedule_decisions ADD PRIMARY KEY (owner_id, instance_id);
                            END IF;
                        END $$;
                        """
                    )
                conn.commit()
            return

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schedule_decisions (
                    owner_id TEXT NOT NULL DEFAULT 'manager',
                    instance_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    instance_type TEXT NOT NULL,
                    env TEXT,
                    owner TEXT,
                    active_window TEXT,
                    off_window TEXT,
                    projected_monthly_saving REAL NOT NULL DEFAULT 0.0,
                    decided_by TEXT NOT NULL,
                    decided_at_utc TEXT NOT NULL,
                    trigger_enabled INTEGER NOT NULL DEFAULT 0,
                    trigger_time_utc TEXT,
                    last_notified_date TEXT,
                    PRIMARY KEY (owner_id, instance_id)
                )
                """
            )
            conn.commit()

    def upsert(self, item: dict[str, Any]) -> dict[str, Any]:
        now = _utc_now()
        owner_id = str(item.get("owner_id") or item["decided_by"])
        row = {
            "owner_id": owner_id,
            "instance_id": str(item["instance_id"]),
            "decision": str(item["decision"]),
            "instance_type": str(item.get("instance_type", "unknown")),
            "env": item.get("env"),
            "owner": item.get("owner"),
            "active_window": item.get("active_window", "—"),
            "off_window": item.get("off_window", "—"),
            "projected_monthly_saving": float(item.get("projected_monthly_saving", 0.0)),
            "decided_by": str(item["decided_by"]),
            "decided_at_utc": now,
        }
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO schedule_decisions (
                            owner_id, instance_id, decision, instance_type, env, owner,
                            active_window, off_window, projected_monthly_saving,
                            decided_by, decided_at_utc
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (owner_id, instance_id) DO UPDATE SET
                            decision = EXCLUDED.decision,
                            instance_type = EXCLUDED.instance_type,
                            env = EXCLUDED.env,
                            owner = EXCLUDED.owner,
                            active_window = EXCLUDED.active_window,
                            off_window = EXCLUDED.off_window,
                            projected_monthly_saving = EXCLUDED.projected_monthly_saving,
                            decided_by = EXCLUDED.decided_by,
                            decided_at_utc = EXCLUDED.decided_at_utc
                        """,
                        (
                            row["owner_id"],
                            row["instance_id"],
                            row["decision"],
                            row["instance_type"],
                            row["env"],
                            row["owner"],
                            row["active_window"],
                            row["off_window"],
                            row["projected_monthly_saving"],
                            row["decided_by"],
                            row["decided_at_utc"],
                        ),
                    )
                conn.commit()
            return row

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO schedule_decisions (
                    owner_id, instance_id, decision, instance_type, env, owner,
                    active_window, off_window, projected_monthly_saving,
                    decided_by, decided_at_utc
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(owner_id, instance_id) DO UPDATE SET
                    decision = excluded.decision,
                    instance_type = excluded.instance_type,
                    env = excluded.env,
                    owner = excluded.owner,
                    active_window = excluded.active_window,
                    off_window = excluded.off_window,
                    projected_monthly_saving = excluded.projected_monthly_saving,
                    decided_by = excluded.decided_by,
                    decided_at_utc = excluded.decided_at_utc
                """,
                (
                    row["owner_id"],
                    row["instance_id"],
                    row["decision"],
                    row["instance_type"],
                    row["env"],
                    row["owner"],
                    row["active_window"],
                    row["off_window"],
                    row["projected_monthly_saving"],
                    row["decided_by"],
                    row["decided_at_utc"],
                ),
            )
            conn.commit()
        return row

    def list_all(self, owner_id: str, decision: Optional[str] = None) -> list[dict[str, Any]]:
        cols = [
            "owner_id",
            "instance_id",
            "decision",
            "instance_type",
            "env",
            "owner",
            "active_window",
            "off_window",
            "projected_monthly_saving",
            "decided_by",
            "decided_at_utc",
            "trigger_enabled",
            "trigger_time_utc",
            "last_notified_date",
        ]
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    if decision:
                        cur.execute(
                            f"SELECT {', '.join(cols)} FROM schedule_decisions WHERE owner_id = %s AND decision = %s ORDER BY decided_at_utc DESC",
                            (owner_id, decision),
                        )
                    else:
                        cur.execute(
                            f"SELECT {', '.join(cols)} FROM schedule_decisions WHERE owner_id = %s ORDER BY decided_at_utc DESC",
                            (owner_id,),
                        )
                    rows = cur.fetchall()
            out = [dict(zip(cols, r)) for r in rows]
            for r in out:
                r["trigger_enabled"] = bool(r["trigger_enabled"])
            return out

        with sqlite3.connect(self.db_path) as conn:
            if decision:
                rows = conn.execute(
                    f"SELECT {', '.join(cols)} FROM schedule_decisions WHERE owner_id = ? AND decision = ? ORDER BY decided_at_utc DESC",
                    (owner_id, decision),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {', '.join(cols)} FROM schedule_decisions WHERE owner_id = ? ORDER BY decided_at_utc DESC",
                    (owner_id,),
                ).fetchall()
        out = [dict(zip(cols, r)) for r in rows]
        for r in out:
            r["trigger_enabled"] = bool(r["trigger_enabled"])
        return out

    def set_trigger(self, owner_id: str, instance_id: str, enabled: bool, trigger_time_utc: Optional[str]) -> bool:
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE schedule_decisions
                        SET trigger_enabled = %s, trigger_time_utc = %s, last_notified_date = NULL
                        WHERE owner_id = %s AND instance_id = %s
                        """,
                        (enabled, trigger_time_utc, owner_id, instance_id),
                    )
                    updated = cur.rowcount > 0
                conn.commit()
            return updated

        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                """
                UPDATE schedule_decisions
                SET trigger_enabled = ?, trigger_time_utc = ?, last_notified_date = NULL
                WHERE owner_id = ? AND instance_id = ?
                """,
                (int(enabled), trigger_time_utc, owner_id, instance_id),
            )
            conn.commit()
            return cur.rowcount > 0

    def list_enabled_triggers(self) -> list[dict[str, Any]]:
        cols = [
            "owner_id",
            "instance_id",
            "instance_type",
            "env",
            "owner",
            "active_window",
            "off_window",
            "projected_monthly_saving",
            "trigger_time_utc",
            "last_notified_date",
        ]
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        SELECT {', '.join(cols)}
                        FROM schedule_decisions
                        WHERE decision = 'plan' AND trigger_enabled = TRUE AND trigger_time_utc IS NOT NULL
                        """
                    )
                    rows = cur.fetchall()
            return [dict(zip(cols, r)) for r in rows]

        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                f"""
                SELECT {', '.join(cols)}
                FROM schedule_decisions
                WHERE decision = 'plan' AND trigger_enabled = 1 AND trigger_time_utc IS NOT NULL
                """
            ).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def mark_notified(self, owner_id: str, instance_id: str, notified_date: str) -> None:
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE schedule_decisions
                        SET last_notified_date = %s
                        WHERE owner_id = %s AND instance_id = %s
                        """,
                        (notified_date, owner_id, instance_id),
                    )
                conn.commit()
            return

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                UPDATE schedule_decisions
                SET last_notified_date = ?
                WHERE owner_id = ? AND instance_id = ?
                """,
                (notified_date, owner_id, instance_id),
            )
            conn.commit()

    def delete(self, owner_id: str, instance_id: str) -> bool:
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM schedule_decisions WHERE owner_id = %s AND instance_id = %s",
                        (owner_id, instance_id),
                    )
                    removed = cur.rowcount > 0
                conn.commit()
            return removed

        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "DELETE FROM schedule_decisions WHERE owner_id = ? AND instance_id = ?",
                (owner_id, instance_id),
            )
            conn.commit()
            return cur.rowcount > 0
