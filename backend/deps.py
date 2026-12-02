"""FastAPI dependencies: DB connection, bearer-token auth, tenant resolution."""
from __future__ import annotations

import hmac
import re
from typing import Iterator

from fastapi import Depends, Header, HTTPException

from backend.config import Settings, get_settings
from backend.database.db import connect


def settings_dep() -> Settings:
    return get_settings()


def get_conn() -> Iterator:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def require_auth(authorization: str | None = Header(default=None), s: Settings = Depends(settings_dep)) -> None:
    token = s.effective_token
    if not token:
        raise HTTPException(503, "BACKEND_API_TOKEN is not configured; refusing to serve protected endpoints in LIVE MODE")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not supplied or not hmac.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(401, "missing or invalid bearer token", headers={"WWW-Authenticate": "Bearer"})


def tenant(x_tenant_id: str | None = Header(default=None), s: Settings = Depends(settings_dep)) -> str:
    t = x_tenant_id or s.default_tenant
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", t):
        raise HTTPException(400, "invalid X-Tenant-ID")
    return t
