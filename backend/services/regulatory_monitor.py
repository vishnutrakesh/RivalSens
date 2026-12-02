"""Regulatory watchlist.

Rules of engagement (enforced in code, not just in docs):
  * Newly discovered text is stored as PENDING_REVIEW with status 'requires_verification' (or 'proposed' for drafts).
    The monitor NEVER sets 'effective' or an effective date on its own, and NEVER creates findings.
  * Only a human setting review_status=REVIEWED makes a development eligible for `regulatory_outcomes()`, and even then a
    future/proposed development can only produce UPCOMING_OBLIGATION, never a violation.
  * Source pages are untrusted data; we only extract (title, link, date, line) with fixed patterns.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import date
from typing import Any
from urllib.parse import urljoin

from backend.config import Settings, get_settings
from backend.database.db import jdump, one, rows, tx, utcnow
from backend.logging_setup import get_logger
from backend.services import notification_service as outbox
from backend.services.http_utils import UnsafeURL, validate_source_url
from backend.services.olostep import DemoOlostep, OlostepClient, ScrapeError

log = get_logger("regulatory")

RELEVANT = {
    "labelling": r"label|display|claim|nutrition|advertis|front[\s-]*of[\s-]*pack|warning",
    "packaging": r"packag",
    "standards": r"food products? standards|additive|protein|nutraceutical|health supplement|sweetener|sugar",
    "dairy": r"milk|dairy",
}
LINK_RE = re.compile(r"\[([^\]]{12,300})\]\((https?://[^)\s]+|/[^)\s]+)\)")
DATE_RES = [
    (re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b"), lambda m: date(int(m[3]), int(m[2]), int(m[1]))),
    (re.compile(r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(\d{4})\b", re.I),
     lambda m: date(int(m[3]), ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(m[2][:3].lower()) + 1, int(m[1]))),
]
IMPACT = {
    "labelling": "May affect label text, claims or on-pack information. Heuristic flag — review the notification text.",
    "packaging": "May affect packaging requirements. Heuristic flag — review the notification text.",
    "standards": "May affect product standards or permitted additives. Heuristic flag — review the notification text.",
    "dairy": "Relevant only if you sell milk/dairy-based products. Heuristic flag — review the notification text.",
}


def _parse_date(text: str) -> str | None:
    for rx, fn in DATE_RES:
        m = rx.search(text)
        if m:
            try:
                return fn(m).isoformat()
            except ValueError:
                continue
    return None


def parse_listing(markdown: str, base_url: str) -> list[dict[str, Any]]:
    """Extract candidate regulatory items from a listing page (markdown). Pure function, easy to test."""
    items, lines = [], (markdown or "").splitlines()
    for i, ln in enumerate(lines):
        for m in LINK_RE.finditer(ln):
            title, href = m.group(1).strip(), m.group(2)
            cats = [k for k, pat in RELEVANT.items() if re.search(pat, title, re.I)]
            if not cats or not re.search(r"regulation|amendment|notification|direction|order|draft|advisory|standards", title, re.I):
                continue
            # Prefer a date on the item's own line; only then look at the neighbouring lines.
            ndate = _parse_date(ln) or _parse_date(" ".join(lines[max(0, i - 1): i])) or _parse_date(" ".join(lines[i + 1: i + 2]))
            status = "proposed" if re.search(r"\bdraft\b", title, re.I) else "requires_verification"
            items.append({"title": title, "source_url": urljoin(base_url, href), "notification_date": ndate,
                          "categories": cats, "excerpt": ln.strip()[:600], "status": status})
    seen, uniq = set(), []
    for it in items:
        k = (it["source_url"], it["title"])
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    return uniq


def check_regulatory(conn: sqlite3.Connection, tenant: str, settings: Settings | None = None, scraper=None) -> dict[str, Any]:
    s = settings or get_settings()
    mode = "demo" if s.demo_mode else "live"
    url = s.regulatory_source_url
    try:
        validate_source_url(url, allowed_hosts=None if s.demo_mode else s.allowed_regulatory_hosts, demo_mode=s.demo_mode, resolve=not s.demo_mode)
    except UnsafeURL as exc:
        return {"ok": False, "error": f"regulatory source rejected: {exc}", "new": [], "changed": []}
    if scraper is None:
        scraper = DemoOlostep(conn) if s.demo_mode else OlostepClient(s, conn)
    try:
        res = scraper.scrape_regulatory(url) if isinstance(scraper, DemoOlostep) else scraper.scrape(url)
    except ScrapeError as exc:
        log.warning("regulatory extraction failed", extra={"err": str(exc)})
        return {"ok": False, "error": str(exc), "new": [], "changed": []}

    new, changed = [], []
    base = "https://demo.rivalsens.example/regulator" if s.demo_mode else url
    for it in parse_listing(res.markdown, base):
        h = hashlib.sha256(jdump([it["title"], it["notification_date"], it["excerpt"]]).encode()).hexdigest()
        with tx(conn):
            ex = one(conn.execute("SELECT * FROM regulatory_updates WHERE tenant_id=? AND source_url=? AND title=?",
                                  (tenant, it["source_url"], it["title"])))
            now = utcnow()
            if ex is None:
                cur = conn.execute("""INSERT INTO regulatory_updates
                    (tenant_id, title, source_url, source_type, notification_date, effective_date, affected_categories_json,
                     excerpt, status, review_status, business_impact, verification_note, content_hash, mode, first_seen_at, last_seen_at)
                    VALUES (?,?,?,?,?,NULL,?,?,?, 'PENDING_REVIEW', ?, ?, ?, ?, ?, ?)""",
                    (tenant, it["title"], it["source_url"], "demo_fixture" if s.demo_mode else "official", it["notification_date"],
                     jdump(it["categories"]), it["excerpt"], it["status"], IMPACT[it["categories"][0]],
                     "Auto-detected from listing page; effective date and applicability NOT established. Read the original notification.",
                     h, mode, now, now))
                rid = cur.lastrowid
                outbox.enqueue(conn, tenant, f"reg:{rid}:{h[:12]}", "regulatory_review",
                               {"message": f"{'[DEMO DATA] ' if s.demo_mode else ''}RivalSens — new regulatory item needs human review:\n"
                                           f"{it['title']}\nSource: {it['source_url']}\nNot yet classified as in force.", "regulation_id": rid})
                new.append(it["title"])
            elif ex["content_hash"] != h:
                conn.execute("""UPDATE regulatory_updates SET content_hash=?, excerpt=?, notification_date=COALESCE(?, notification_date),
                                review_status='PENDING_REVIEW', last_seen_at=? WHERE id=?""",
                             (h, it["excerpt"], it["notification_date"], now, ex["id"]))
                outbox.enqueue(conn, tenant, f"reg:{ex['id']}:{h[:12]}", "regulatory_review",
                               {"message": f"RivalSens — regulatory item changed, re-review needed:\n{it['title']}\n{it['source_url']}",
                                "regulation_id": ex["id"]})
                changed.append(it["title"])
            else:
                conn.execute("UPDATE regulatory_updates SET last_seen_at=? WHERE id=?", (now, ex["id"]))
    log_ok = len(new) + len(changed)
    return {"ok": True, "new": new, "changed": changed, "scanned_at": utcnow(), "detected": log_ok}
