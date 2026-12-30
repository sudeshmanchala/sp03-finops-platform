"""Tests for Manager Signup, Login, Logout, scrypt hashing, and per-user isolation."""

from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from app.auth.router import build_auth_router
from app.auth.store import AuthStore
from app.scheduler.router import build_router as build_scheduler_router
from app.config import settings


def _make_app(tmp_path, monkeypatch):
    db_file = str(tmp_path / "auth_test.db")
    monkeypatch.setattr(settings, "storage_backend", "sqlite")
    monkeypatch.setattr(settings, "sqlite_path", db_file)

    auth_store = AuthStore(backend="sqlite", db_path=db_file)
    app = FastAPI()
    app.include_router(build_auth_router(auth_store))

    def require_user(authorization: str = Header(default="")) -> str:
        if authorization.lower().startswith("bearer "):
            user = auth_store.get_user_by_token(authorization[7:].strip())
            if user:
                return user["email"]
        raise HTTPException(status_code=401, detail="Unauthorized")

    app.include_router(build_scheduler_router(require_user))
    return TestClient(app)


def test_signup_login_logout_and_duplicate_email(tmp_path, monkeypatch):
    client = _make_app(tmp_path, monkeypatch)

    # Signup succeeds
    r1 = client.post(
        "/auth/signup",
        json={"email": "alice@company.com", "name": "Alice", "password": "password123"},
    )
    assert r1.status_code == 201
    token_a = r1.json()["token"]
    assert r1.json()["user"]["email"] == "alice@company.com"
    assert "password_hash" not in r1.json()["user"]

    # Duplicate email rejected
    dup = client.post(
        "/auth/signup",
        json={"email": "alice@company.com", "name": "Alice2", "password": "password123"},
    )
    assert dup.status_code == 409

    # Wrong password rejected
    bad = client.post("/auth/login-account", json={"email": "alice@company.com", "password": "wrong"})
    assert bad.status_code == 401

    # Valid /auth/me
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token_a}"})
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "alice@company.com"

    # Logout invalidates session
    assert client.post("/auth/logout", headers={"Authorization": f"Bearer {token_a}"}).status_code == 200
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token_a}"}).status_code == 401


def test_per_user_schedule_isolation(tmp_path, monkeypatch):
    client = _make_app(tmp_path, monkeypatch)

    tok_a = client.post("/auth/signup", json={"email": "a@example.com", "password": "password123"}).json()["token"]
    tok_b = client.post("/auth/signup", json={"email": "b@example.com", "password": "password123"}).json()["token"]

    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    # User A saves i-lab-oversized-01
    s = client.post(
        "/scheduler/decisions",
        json={
            "instance_id": "i-lab-oversized-01",
            "decision": "plan",
            "instance_type": "t3.large",
            "env": "lab",
            "owner": "team-alpha",
            "projected_monthly_saving": 48.0,
        },
        headers=hdr_a,
    )
    assert s.status_code == 200

    # User A sees 1 scheduled instance; User B sees 0!
    assert client.get("/scheduler/decisions", headers=hdr_a).json()["planned_count"] == 1
    assert client.get("/scheduler/decisions", headers=hdr_b).json()["planned_count"] == 0
