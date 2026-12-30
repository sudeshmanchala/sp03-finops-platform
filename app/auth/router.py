"""FastAPI router for Manager Signup, Login, Logout, and Session Info."""

from __future__ import annotations

import re

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel

from app.auth.store import AuthStore

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SignupRequest(BaseModel):
    email: str
    password: str
    name: str = ""


class LoginAccountRequest(BaseModel):
    email: str
    password: str


def build_auth_router(auth_store: AuthStore) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["auth"])

    @router.post("/signup", status_code=status.HTTP_201_CREATED)
    def signup(req: SignupRequest) -> dict:
        email = req.email.strip().lower()
        if not EMAIL_RE.match(email):
            raise HTTPException(status_code=400, detail="Please enter a valid email address.")
        if len(req.password) < 6:
            raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
        try:
            user = auth_store.create_user(email=email, name=req.name, password=req.password)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        token = auth_store.create_session(user["user_id"])
        return {"token": token, "user": user}

    @router.post("/login-account")
    def login_account(req: LoginAccountRequest) -> dict:
        user = auth_store.authenticate(req.email, req.password)
        if not user:
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        token = auth_store.create_session(user["user_id"])
        return {"token": token, "user": user}

    @router.post("/logout")
    def logout(authorization: str = Header(default="")) -> dict:
        if authorization.lower().startswith("bearer "):
            auth_store.delete_session(authorization[7:].strip())
        return {"status": "logged_out"}

    @router.get("/me")
    def me(authorization: str = Header(default="")) -> dict:
        if not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Missing session token.")
        token = authorization[7:].strip()
        user = auth_store.get_user_by_token(token)
        if not user:
            raise HTTPException(status_code=401, detail="Invalid or expired session token.")
        return {"user": user}

    return router
