"""User & session store backed by PostgreSQL (or SQLite fallback).

Passwords are hashed with stdlib scrypt + per-user random 16-byte salt.
Never stores plaintext passwords.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.config import settings

SESSION_TTL_HOURS = 24


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
    return f"scrypt${salt}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, salt, expected_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        derived = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
        return hmac.compare_digest(derived.hex(), expected_hex)
    except Exception:
        return False


def mask_api_key(key: Optional[str]) -> Optional[str]:
    cleaned = (key or "").strip()
    if not cleaned:
        return None
    if len(cleaned) <= 7:
        return "***"
    return f"{cleaned[:3]}...{cleaned[-4:]}"


class AuthStore:
    def __init__(
        self,
        backend: Optional[str] = None,
        db_path: Optional[str] = None,
        database_url: Optional[str] = None,
    ) -> None:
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
                        CREATE TABLE IF NOT EXISTS users (
                            user_id TEXT PRIMARY KEY,
                            email TEXT UNIQUE NOT NULL,
                            name TEXT NOT NULL,
                            password_hash TEXT NOT NULL,
                            created_at_utc TEXT NOT NULL,
                            resend_api_key TEXT
                        )
                        """
                    )
                    cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS resend_api_key TEXT")
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sessions (
                            token TEXT PRIMARY KEY,
                            user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                            expires_at_utc TEXT NOT NULL
                        )
                        """
                    )
                conn.commit()
            return

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL,
                    resend_api_key TEXT
                )
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            if "resend_api_key" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN resend_api_key TEXT")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    expires_at_utc TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
                )
                """
            )
            conn.commit()

    def create_user(self, email: str, name: str, password: str) -> dict[str, Any]:
        norm_email = email.strip().lower()
        clean_name = name.strip() or norm_email.split("@")[0]
        user_id = f"usr-{uuid.uuid4().hex[:12]}"
        pw_hash = hash_password(password)
        now = _utc_now().isoformat()

        if self.backend == "postgres":
            import psycopg

            try:
                with psycopg.connect(self.database_url) as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO users (user_id, email, name, password_hash, created_at_utc) VALUES (%s,%s,%s,%s,%s)",
                            (user_id, norm_email, clean_name, pw_hash, now),
                        )
                    conn.commit()
            except Exception as exc:
                if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                    raise ValueError("An account with this email already exists.") from exc
                raise
        else:
            try:
                with sqlite3.connect(self.db_path) as conn:
                    conn.execute(
                        "INSERT INTO users (user_id, email, name, password_hash, created_at_utc) VALUES (?,?,?,?,?)",
                        (user_id, norm_email, clean_name, pw_hash, now),
                    )
                    conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ValueError("An account with this email already exists.") from exc

        return {"user_id": user_id, "email": norm_email, "name": clean_name, "created_at_utc": now}

    def authenticate(self, email: str, password: str) -> Optional[dict[str, Any]]:
        norm_email = email.strip().lower()
        row = None
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT user_id, email, name, password_hash, created_at_utc FROM users WHERE email = %s",
                        (norm_email,),
                    )
                    row = cur.fetchone()
        else:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute(
                    "SELECT user_id, email, name, password_hash, created_at_utc FROM users WHERE email = ?",
                    (norm_email,),
                ).fetchone()

        if not row:
            return None
        if not verify_password(password, row[3]):
            return None
        return {"user_id": row[0], "email": row[1], "name": row[2], "created_at_utc": row[4]}

    def create_session(self, user_id: str) -> str:
        token = secrets.token_hex(32)
        expires = (_utc_now() + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO sessions (token, user_id, expires_at_utc) VALUES (%s,%s,%s)",
                        (token, user_id, expires),
                    )
                conn.commit()
        else:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    "INSERT INTO sessions (token, user_id, expires_at_utc) VALUES (?,?,?)",
                    (token, user_id, expires),
                )
                conn.commit()
        return token

    def get_user_by_token(self, token: str) -> Optional[dict[str, Any]]:
        if not token:
            return None
        row = None
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT u.user_id, u.email, u.name, s.expires_at_utc
                        FROM sessions s
                        JOIN users u ON u.user_id = s.user_id
                        WHERE s.token = %s
                        """,
                        (token,),
                    )
                    row = cur.fetchone()
        else:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute(
                    """
                    SELECT u.user_id, u.email, u.name, s.expires_at_utc
                    FROM sessions s
                    JOIN users u ON u.user_id = s.user_id
                    WHERE s.token = ?
                    """,
                    (token,),
                ).fetchone()

        if not row:
            return None
        if datetime.fromisoformat(row[3]) < _utc_now():
            self.delete_session(token)
            return None
        return {"user_id": row[0], "email": row[1], "name": row[2]}

    def delete_session(self, token: str) -> None:
        if not token:
            return
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM sessions WHERE token = %s", (token,))
                conn.commit()
        else:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                conn.commit()

    def set_resend_api_key(self, email: str, api_key: Optional[str]) -> bool:
        norm_email = email.strip().lower()
        cleaned = (api_key or "").strip() or None
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE users SET resend_api_key = %s WHERE email = %s",
                        (cleaned, norm_email),
                    )
                    updated = cur.rowcount > 0
                conn.commit()
            return updated

        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                "UPDATE users SET resend_api_key = ? WHERE email = ?",
                (cleaned, norm_email),
            )
            conn.commit()
            return cur.rowcount > 0

    def get_resend_api_key(self, email: str) -> Optional[str]:
        norm_email = email.strip().lower()
        if self.backend == "postgres":
            import psycopg

            with psycopg.connect(self.database_url) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT resend_api_key FROM users WHERE email = %s", (norm_email,))
                    row = cur.fetchone()
        else:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute("SELECT resend_api_key FROM users WHERE email = ?", (norm_email,)).fetchone()
        return (row[0] or "").strip() or None if row else None
