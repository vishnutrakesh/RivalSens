"""Olostep integration (https://docs.olostep.com).

Verified contract (docs fetched during implementation):
  POST {base}/scrapes   Authorization: Bearer <key>
  body    {"url_to_scrape": str, "formats": ["markdown"]}
  200     {"id", "object":"scrape", "result": {"markdown_content", "markdown_hosted_url", "page_metadata": {"status_code","title"}}}
  errors  400 invalid_url/dns_resolution_failed · 402 key invalid/exhausted · 502 tls_error · 504 scrape_poll_timeout ("safe to retry")

The DemoOlostep class serves explicitly labelled fictional fixtures; it never contacts the network and is never
used as a silent fallback for the live client.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import httpx

from backend.config import ROOT, Settings
from backend.services.http_utils import RetryableError, log_api_call, with_backoff
from backend.logging_setup import get_logger

log = get_logger("olostep")
FIXTURES = ROOT / "data" / "fixtures"


class ScrapeError(Exception):
    def __init__(self, message: str, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable, self.status = retryable, status


@dataclass
class ScrapeResult:
    url: str
    status_code: int | None
    markdown: str
    title: str | None
    mode: str                      # 'live' | 'demo'
    provider_id: str | None = None


class OlostepClient:
    mode = "live"

    def __init__(self, settings: Settings, conn=None, http: httpx.Client | None = None):
        self.s, self.conn = settings, conn
        self._http = http

    def _post(self, payload: dict) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.s.olostep_api_key}", "Content-Type": "application/json"}
        client = self._http or httpx.Client(timeout=self.s.http_timeout)
        try:
            return client.post(f"{self.s.olostep_base_url}/scrapes", json=payload, headers=headers)
        finally:
            if self._http is None:
                client.close()

    def scrape(self, url: str) -> ScrapeResult:
        if not self.s.olostep_api_key:
            raise ScrapeError("OLOSTEP_API_KEY is not configured (LIVE MODE needs real credentials)")

        def attempt() -> ScrapeResult:
            try:
                resp = self._post({"url_to_scrape": url, "formats": ["markdown"]})
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                log_api_call(self.conn, "olostep", "/scrapes", False, None, repr(exc))
                raise RetryableError(f"network error: {exc!r}")
            code = resp.status_code
            log_api_call(self.conn, "olostep", "/scrapes", code == 200, code, None if code == 200 else resp.text[:200])
            if code == 200:
                body = resp.json()
                res = body.get("result") or {}
                meta = res.get("page_metadata") or {}
                md = res.get("markdown_content")
                if md is None:
                    raise ScrapeError("Olostep response contained no markdown_content", status=code)
                return ScrapeResult(url, meta.get("status_code"), md, meta.get("title"), "live", body.get("id"))
            if code in (429, 500, 504) or code >= 503:
                raise RetryableError(f"Olostep HTTP {code}")
            msg = {400: "Olostep rejected the URL (invalid_url / dns_resolution_failed)",
                   402: "Olostep API key invalid or credits exhausted",
                   404: "Olostep scrape not found",
                   502: "Olostep could not negotiate TLS with the target site"}.get(code, f"Olostep HTTP {code}")
            raise ScrapeError(msg, retryable=False, status=code)

        try:
            return with_backoff(attempt, attempts=self.s.http_max_retries, base=self.s.http_retry_base, label="olostep.scrape")
        except RetryableError as exc:
            raise ScrapeError(f"Olostep unavailable after {self.s.http_max_retries} attempts: {exc}", retryable=True)


# --------------------------------------------------------------------------- demo

SCENARIO_STATES = ["baseline", "changed", "corrected", "failure"]


def get_demo_state(conn) -> str:
    r = conn.execute("SELECT value FROM demo_state WHERE key='scenario'").fetchone()
    return r["value"] if r else "baseline"


def set_demo_state(conn, state: str) -> None:
    conn.execute("INSERT INTO demo_state(key,value) VALUES('scenario',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (state,))


class DemoOlostep:
    """Serves clearly-labelled FICTIONAL fixtures. The scenario product follows the demo state machine."""
    mode = "demo"

    def __init__(self, conn):
        self.conn = conn
        self.index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))

    def scrape(self, url: str) -> ScrapeResult:
        entry = self.index["pages"].get(url)
        if not entry:
            raise ScrapeError(f"no demo fixture registered for {url} (DEMO MODE never fetches live pages)")
        if "scenario" in entry:
            state = get_demo_state(self.conn)
            if state == "failure":
                raise ScrapeError("simulated extraction failure (demo): source returned HTTP 503", retryable=True, status=503)
            fname = entry["scenario"][state]
        else:
            fname = entry["file"]
        text = (FIXTURES / "pages" / fname).read_text(encoding="utf-8")
        return ScrapeResult(url, 200, text, entry.get("title"), "demo", f"demo:{fname}")

    def scrape_regulatory(self, url: str) -> ScrapeResult:
        text = (FIXTURES / "pages" / self.index["regulatory_page"]).read_text(encoding="utf-8")
        return ScrapeResult(url, 200, text, "FICTIONAL demo regulator listing", "demo", "demo:regulatory")


def get_scraper(settings: Settings, conn):
    return DemoOlostep(conn) if settings.demo_mode else OlostepClient(settings, conn)
