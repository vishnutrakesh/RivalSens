"""Bounded retries with exponential backoff + URL safety guard + API call logging."""
from __future__ import annotations

import ipaddress
import socket
import time
from typing import Callable, TypeVar
from urllib.parse import urlparse

from backend.database.db import utcnow
from backend.logging_setup import get_logger

log = get_logger("http")
T = TypeVar("T")


class RetryableError(Exception):
    """Raised by callers to signal that an attempt may be repeated."""


def with_backoff(fn: Callable[[], T], *, attempts: int, base: float, label: str,
                 sleep: Callable[[float], None] = time.sleep) -> T:
    """Run fn up to `attempts` times; only RetryableError triggers another attempt. Delay = base * 2**n (+ no jitter, bounded)."""
    last: Exception | None = None
    for n in range(max(1, attempts)):
        try:
            return fn()
        except RetryableError as exc:
            last = exc
            if n == attempts - 1:
                break
            delay = min(base * (2 ** n), 30.0)
            log.warning("retrying after transient failure", extra={"op": label, "attempt": n + 1, "delay_s": delay, "err": str(exc)})
            sleep(delay)
    assert last is not None
    raise last


def log_api_call(conn, service: str, endpoint: str, ok: bool, status: int | None, error: str | None = None) -> None:
    if conn is None:
        return
    try:
        conn.execute("INSERT INTO api_call_log (service, endpoint, ok, status_code, error, at) VALUES (?,?,?,?,?,?)",
                     (service, endpoint, int(ok), status, (error or "")[:300] or None, utcnow()))
    except Exception:  # logging must never break the main flow
        log.exception("could not write api_call_log")


# --------------------------------------------------------------------------- URL guard

class UnsafeURL(ValueError):
    pass


DEMO_HOST_SUFFIX = ".example"       # RFC 2606 reserved: guaranteed never to resolve to a real site


def _is_public_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast or a.is_unspecified)


def validate_source_url(url: str, *, allowed_hosts: tuple[str, ...] | None = None, company_domain: str | None = None,
                        demo_mode: bool = False, resolve: bool = True) -> str:
    """Return the normalised URL or raise UnsafeURL. Guards against SSRF to private networks and off-domain fetches."""
    p = urlparse(url.strip())
    if p.scheme not in ("http", "https"):
        raise UnsafeURL("only http(s) URLs are allowed")
    host = (p.hostname or "").lower()
    if not host:
        raise UnsafeURL("URL has no host")
    if p.username or p.password:
        raise UnsafeURL("credentials in URLs are not allowed")
    if demo_mode and host.endswith(DEMO_HOST_SUFFIX):
        return url.strip()
    if host.endswith(DEMO_HOST_SUFFIX):
        raise UnsafeURL("demo fixture hosts are only valid in DEMO MODE")
    if host in ("localhost",) or host.endswith((".local", ".internal", ".localhost")):
        raise UnsafeURL("local/internal hostnames are not allowed")
    try:
        ipaddress.ip_address(host)
        if not _is_public_ip(host):
            raise UnsafeURL("private or reserved IP addresses are not allowed")
    except ValueError as exc:
        if isinstance(exc, UnsafeURL):
            raise
    if allowed_hosts is not None and not any(host == h or host.endswith("." + h) for h in allowed_hosts):
        raise UnsafeURL(f"host '{host}' is not on the allow-list ({', '.join(allowed_hosts)})")
    if company_domain:
        d = company_domain.lower().lstrip(".")
        if not (host == d or host.endswith("." + d) or host == "www." + d):
            raise UnsafeURL(f"host '{host}' does not belong to the confirmed company domain '{d}'")
    if resolve:
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror:
            return url.strip()          # unresolved here; Olostep resolves it (and will report dns_resolution_failed)
        for info in infos:
            if not _is_public_ip(info[4][0]):
                raise UnsafeURL("host resolves to a private or reserved address")
    return url.strip()
