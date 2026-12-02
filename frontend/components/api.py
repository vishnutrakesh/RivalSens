"""Thin HTTP client for the RivalSens backend (the frontend never touches the database directly)."""
from __future__ import annotations

import os

import httpx
import streamlit as st

try:                                   # loads the project's .env, so the UI sends the same token the backend expects
    from backend import config as _config  # noqa: F401
except ImportError:
    pass

BASE = os.environ.get("BACKEND_URL", "http://localhost:8000").rstrip("/")
TOKEN = os.environ.get("BACKEND_API_TOKEN") or os.environ.get("FRONTEND_API_TOKEN") or "demo-token"


class ApiError(Exception):
    pass


def call(method: str, path: str, **kw):
    try:
        r = httpx.request(method, f"{BASE}{path}", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=180, **kw)
    except httpx.HTTPError as exc:
        raise ApiError(f"Cannot reach the backend at {BASE} ({exc.__class__.__name__}). Start it with: uvicorn backend.main:app --port 8000")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except Exception:
            detail = r.text
        raise ApiError(f"{r.status_code}: {detail}")
    return r.json()


def get(path, **params):
    return call("GET", path, params={k: v for k, v in params.items() if v is not None})


def post(path, body=None, **params):
    return call("POST", path, json=body, params=params or None)


def patch(path, body):
    return call("PATCH", path, json=body)


def safe(fn, *a, default=None, **k):
    """Run an API call; show a plain-language error and return `default` on failure."""
    try:
        return fn(*a, **k)
    except ApiError as exc:
        st.error(str(exc))
        return default


def public_health():
    try:
        return httpx.get(f"{BASE}/health", timeout=5).json()
    except Exception:
        return None
