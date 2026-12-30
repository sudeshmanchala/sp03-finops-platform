"""Persistence store for EC2 Schedule Advisor decisions (PostgreSQL + SQLite)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from app.config import settings


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ScheduleDecisionStore:
    """Stores Plan Schedule / Keep 24/7 choices across refreshes and restarts."""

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
                            instance_id TEXT PRIMARY KEY,
                            decision TEXT NOT NULL,
                            instance_type TEXT NOT NULL,
                            env TEXT,
                            owner TEXT,
                            active_window TEXT,
                            off_window TEXT,
                            projected_monthly_saving DOUBLE PRECISION NOT NULL DEFAULT 0.0,
                            decided_by TEXT NOT NULL,
                            decided_at_utc TEXT NOT NULL
                        )
                        """
                    )
                conn.commit()
            return

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schedule_decisions (
                    instance_id TEXT PRIMARY KEY,
                    decision TEXT NOT NULL,
                    instance_type TEXT NOT NULL,
                    env TEXT,
                    owner TEXT,
                    active_window TEXT,
                    off_window TEXT,
                    projected_monthly_saving REAL NOT NULL DEFAULT 0.0,
                    decided_by TEXT NOT NULL,
                    decided_at_utc TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def upsert(self, item: dict[str, Any]) -> dict[str, Any]:
        now = _utc_now()
        row = {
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
                            instance_id, decision, instance_type, env, owner,
                            active_window, off_window, projected_monthly_saving,
                            decided_by, decided_at_utc
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (instance_id) DO UPDATE SET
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
                    instance_id, decision, instance_type, env, owner,
                    active_window, off_window, projected_monthly_saving,
                    decided_by, decided_at_utc
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(instance_id) DO UPDATE SET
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

    def list_all(self, decision: Optional[str] = None) -> list[dict[str, Any]]:
        cols = [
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
        ]
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    if decision:
                        cur.execute(
                            f"SELECT {', '.join(cols)} FROM schedule_decisions WHERE decision = %s ORDER BY decided_at_utc DESC",
                            (decision,),
                        )
                    else:
                        cur.execute(f"SELECT {', '.join(cols)} FROM schedule_decisions ORDER BY decided_at_utc DESC")
                    rows = cur.fetchall()
            return [dict(zip(cols, r)) for r in rows]

        with sqlite3.connect(self.db_path) as conn:
            if decision:
                rows = conn.execute(
                    f"SELECT {', '.join(cols)} FROM schedule_decisions WHERE decision = ? ORDER BY decided_at_utc DESC",
                    (decision,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {', '.join(cols)} FROM schedule_decisions ORDER BY decided_at_utc DESC"
                ).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def delete(self, instance_id: str) -> bool:
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM schedule_decisions WHERE instance_id = %s", (instance_id,))
                    removed = cur.rowcount > 0
                conn.commit()
            return removed

        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute("DELETE FROM schedule_decisions WHERE instance_id = ?", (instance_id,))
            conn.commit()
            return cur.rowcount > 0
