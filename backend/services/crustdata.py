"""Crustdata integration (https://docs.crustdata.com), company discovery + enrichment.

Verified against the 2025-11-01 API docs:
  POST {base}/company/search     headers: authorization: Bearer <key>, x-api-version: 2025-11-01, content-type: application/json
  body: {"search": {"query": str, "mode": "hybrid"}, "filters": {...}, "fields": [dot.paths], "limit": int}
        or  {"filters": {"field": "basic_info.primary_domain", "type": "=", "value": "x.com"}, "fields": [...], "limit": 1}
  response: {"companies": [{"crustdata_company_id": n, "basic_info": {...}, "headcount": {...}, ...}], "next_cursor", "total_count"}

NOT verified (docs behind login / not retrievable): the /company/enrich request & response bodies and a company
description field. We therefore enrich via the verified search-by-domain filter and never invent missing fields.
Crustdata identification is a *lead*, not proof of product ownership, FSSAI licensing or compliance.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from backend.config import ROOT, Settings
from backend.database.db import jdump, jload, utcnow
from backend.logging_setup import get_logger
from backend.services.http_utils import RetryableError, log_api_call, with_backoff

log = get_logger("crustdata")

# basic_info.industries is in Crustdata's docs but the live API rejected it (HTTP 400, 2 Dec 2026), so it is not requested.
# The industry comes from taxonomy.professional_network_industry (named in the docs). If the API rejects ANY requested
# field, _search drops it and retries once, so a docs/API mismatch never takes discovery down.
FIELDS = ["basic_info.name", "basic_info.primary_domain", "taxonomy.professional_network_industry",
          "locations.headquarters", "locations.country", "headcount.total"]


def invalid_fields(message: str) -> list[str]:
    """Field paths Crustdata names after 'Invalid fields:' (ignores its 'Did you mean ...' suggestions)."""
    m = re.search(r"Invalid fields?:(.*?)(?:Did you mean|\"metadata\"|$)", message, re.S)
    return re.findall(r"[a-z_]+(?:\.[a-z_0-9]+)+", m.group(1)) if m else []


class CrustdataError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class CompanyProfile:
    name: str
    domain: str | None
    industry: str | None = None
    description: str | None = None          # None unless the API actually returned one
    employee_count: int | None = None
    headquarters: str | None = None
    country: str | None = None
    crustdata_company_id: str | None = None
    match_basis: str = "ranked_search_result"
    crustdata_confidence: str | None = None  # the API does not document a confidence score; shown as "not provided"
    data_source: str = "live"
    raw: dict[str, Any] = field(default_factory=dict)
    cached: bool = False


def _s(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v if x) or None
    if isinstance(v, dict):
        return ", ".join(str(x) for x in v.values() if x) or None
    return str(v)


def parse_company(c: dict[str, Any], match_basis: str, source: str = "live") -> CompanyProfile:
    bi, loc, hc = c.get("basic_info") or {}, c.get("locations") or {}, c.get("headcount") or {}
    total = hc.get("total")
    return CompanyProfile(
        name=bi.get("name") or "(unnamed)", domain=(bi.get("primary_domain") or None),
        industry=_s((c.get("taxonomy") or {}).get("professional_network_industry") or bi.get("industries")), description=_s(bi.get("description")),
        employee_count=int(total) if isinstance(total, (int, float)) else None,
        headquarters=_s(loc.get("headquarters")), country=_s(loc.get("country")),
        crustdata_company_id=str(c["crustdata_company_id"]) if c.get("crustdata_company_id") is not None else None,
        match_basis=match_basis, crustdata_confidence=_s(c.get("confidence")), data_source=source, raw=c)


class CrustdataClient:
    mode = "live"

    def __init__(self, settings: Settings, conn=None, http: httpx.Client | None = None):
        self.s, self.conn, self._http = settings, conn, http

    # -- cache -----------------------------------------------------------------------
    def _cache_get(self, key: str) -> dict | None:
        if self.conn is None:
            return None
        r = self.conn.execute("SELECT response_json, expires_at FROM api_cache WHERE cache_key=?", (key,)).fetchone()
        if r and r["expires_at"] > utcnow():
            return jload(r["response_json"])
        return None

    def _cache_put(self, key: str, data: dict) -> None:
        if self.conn is None:
            return
        exp = (datetime.now(timezone.utc) + timedelta(hours=self.s.crustdata_cache_ttl_hours)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        self.conn.execute("""INSERT INTO api_cache(cache_key, service, response_json, fetched_at, expires_at) VALUES(?,?,?,?,?)
                             ON CONFLICT(cache_key) DO UPDATE SET response_json=excluded.response_json,
                             fetched_at=excluded.fetched_at, expires_at=excluded.expires_at""",
                           (key, "crustdata", jdump(data), utcnow(), exp))

    # -- transport -------------------------------------------------------------------
    def _search(self, body: dict) -> tuple[dict, bool]:
        if not self.s.crustdata_api_key:
            raise CrustdataError("CRUSTDATA_API_KEY is not configured (LIVE MODE needs real credentials)")
        key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        cached = self._cache_get(key)
        if cached is not None:
            return cached, True
        headers = {"authorization": f"Bearer {self.s.crustdata_api_key}", "content-type": "application/json",
                   "x-api-version": self.s.crustdata_api_version}

        def attempt() -> dict:
            client = self._http or httpx.Client(timeout=self.s.http_timeout)
            try:
                resp = client.post(f"{self.s.crustdata_base_url}/company/search", json=body, headers=headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                log_api_call(self.conn, "crustdata", "/company/search", False, None, repr(exc))
                raise RetryableError(repr(exc))
            finally:
                if self._http is None:
                    client.close()
            log_api_call(self.conn, "crustdata", "/company/search", resp.status_code == 200, resp.status_code,
                         None if resp.status_code == 200 else resp.text[:200])
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code == 429 or resp.status_code >= 500:
                raise RetryableError(f"HTTP {resp.status_code}")
            raise CrustdataError(f"Crustdata HTTP {resp.status_code}: {resp.text[:1500]}", resp.status_code)

        try:
            try:
                data = with_backoff(attempt, attempts=self.s.http_max_retries, base=self.s.http_retry_base, label="crustdata.search")
            except CrustdataError as exc:
                bad = invalid_fields(str(exc)) if exc.status == 400 else []
                kept = [f for f in body.get("fields", []) if f not in bad]
                if not bad or not kept or kept == body.get("fields"):
                    raise
                log.warning("crustdata rejected fields; retrying without them", extra={"dropped": bad})
                body = {**body, "fields": kept}
                data = with_backoff(attempt, attempts=self.s.http_max_retries, base=self.s.http_retry_base, label="crustdata.search")
        except RetryableError as exc:
            raise CrustdataError(f"Crustdata unavailable after retries: {exc}")
        self._cache_put(key, data)
        return data, False

    # -- public API ------------------------------------------------------------------
    def discover(self, query: str, limit: int = 10, country: str | None = None) -> list[CompanyProfile]:
        body: dict[str, Any] = {"search": {"query": query, "mode": "hybrid"}, "fields": FIELDS, "limit": min(limit, 100)}
        if country:   # only if the caller supplies a value valid for Crustdata's locations.country
            body["filters"] = {"field": "locations.country", "type": "=", "value": country}
        data, cached = self._search(body)
        out = [parse_company(c, "ranked_search_result") for c in data.get("companies", [])]
        for o in out:
            o.cached = cached
        return out

    def enrich_by_domain(self, domain: str) -> CompanyProfile | None:
        body = {"filters": {"field": "basic_info.primary_domain", "type": "=", "value": domain.lower()},
                "fields": FIELDS, "limit": 1}
        data, cached = self._search(body)
        comps = data.get("companies", [])
        if not comps:
            return None
        p = parse_company(comps[0], "exact_domain")
        p.cached = cached
        return p


# --------------------------------------------------------------------------- demo

class DemoCrustdata:
    """Fictional companies, clearly labelled. Never mixed with live results."""
    mode = "demo"

    def __init__(self):
        self.data = json.loads((ROOT / "data" / "fixtures" / "crustdata_demo.json").read_text(encoding="utf-8"))["companies"]

    def _to_profile(self, c: dict, basis: str) -> CompanyProfile:
        return CompanyProfile(
            name=c["name"], domain=c["domain"], industry=c.get("industry"), description=c.get("description"),
            employee_count=c.get("employee_count"), headquarters=c.get("headquarters"), country=c.get("country"),
            crustdata_company_id=c.get("id"), match_basis=basis, crustdata_confidence=None, data_source="demo", raw=c)

    def discover(self, query: str, limit: int = 10, country: str | None = None) -> list[CompanyProfile]:
        terms = [t for t in query.lower().split() if len(t) > 2]
        hits = [c for c in self.data if not terms or any(t in (c["name"] + " " + c["description"] + " " + c["domain"]).lower() for t in terms)]
        return [self._to_profile(c, "demo_fixture_search") for c in (hits or self.data)[:limit]]

    def enrich_by_domain(self, domain: str) -> CompanyProfile | None:
        for c in self.data:
            if c["domain"] == domain.lower():
                return self._to_profile(c, "exact_domain")
        return None


def get_company_client(settings: Settings, conn):
    return DemoCrustdata() if settings.demo_mode else CrustdataClient(settings, conn)
