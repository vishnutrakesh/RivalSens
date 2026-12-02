"""Monitoring orchestration: fetch -> validate -> snapshot -> identity -> evaluate -> findings/outbox.

Idempotency: `run_key` is UNIQUE per tenant. Repeating a request with the same key returns the stored run and does
nothing else, so an n8n retry/replay can never double-process. Logical findings are additionally deduplicated by a
stable finding_key, and notifications by the outbox dedupe_key.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from backend.config import Settings, get_settings
from backend.database.db import jdump, jload, one, rows, tx, utcnow
from backend.logging_setup import get_logger
from backend.services import findings_service
from backend.services.compliance_engine import evaluate, regulatory_outcomes
from backend.services.extraction import assess_quality, content_hash, extract_product, validate_scrape
from backend.services.olostep import ScrapeError, get_scraper
from backend.services.product_matcher import resolve_identity

log = get_logger("monitor")


def load_rules(conn: sqlite3.Connection, versions: dict[str, int] | None = None) -> dict[str, dict]:
    """Active (or explicitly pinned) rule versions -> {check_id: {version, params}}."""
    out: dict[str, dict] = {}
    for r in rows(conn.execute("SELECT * FROM rule_versions ORDER BY check_id, version")):
        pinned = versions.get(r["check_id"]) if versions else None
        if pinned is not None:
            if r["version"] == pinned:
                out[r["check_id"]] = {"version": r["version"], "params": jload(r["params_json"], {})}
        elif r["active"]:
            out[r["check_id"]] = {"version": r["version"], "params": jload(r["params_json"], {})}   # last active wins
    return out


def label_dict(row: dict | None) -> dict | None:
    if not row:
        return None
    d = dict(row)
    d["approved_claims"] = jload(row["approved_claims_json"], [])
    return d


def targets(conn: sqlite3.Connection, tenant: str, mode: str, product_ids: list[int] | None = None) -> list[dict]:
    clause = "c.data_source = 'demo'" if mode == "demo" else "c.data_source != 'demo'"
    sql = f"""SELECT s.id AS source_id, s.url, s.verified_mapping, s.packaging_version AS source_pack, p.id AS product_id,
                     p.name AS product_name, p.sku, p.gtin, p.category, c.id AS company_id, c.name AS company_name
              FROM product_sources s JOIN products p ON p.id=s.product_id JOIN companies c ON c.id=p.company_id
              WHERE s.tenant_id=? AND s.active=1 AND p.active=1 AND c.confirmed=1 AND {clause}"""
    args: list[Any] = [tenant]
    if product_ids:
        sql += f" AND p.id IN ({','.join('?' * len(product_ids))})"
        args += product_ids
    return rows(conn.execute(sql + " ORDER BY p.id, s.id", args))


def run_monitoring(conn: sqlite3.Connection, tenant: str, run_key: str, product_ids: list[int] | None = None,
                   trigger: str = "api", settings: Settings | None = None, scraper=None) -> dict[str, Any]:
    s = settings or get_settings()
    scraper = scraper or get_scraper(s, conn)
    started = utcnow()

    # Claim the run_key atomically. Exactly one caller wins; everyone else gets the stored run back.
    with tx(conn):
        cur = conn.execute("""INSERT OR IGNORE INTO monitoring_runs (tenant_id, run_key, trigger, mode, status, started_at)
                              VALUES (?,?,?,?, 'running', ?)""", (tenant, run_key, trigger, scraper.mode, started))
        won = cur.rowcount == 1
        run = one(conn.execute("SELECT * FROM monitoring_runs WHERE tenant_id=? AND run_key=?", (tenant, run_key)))
    if not won:
        log.info("duplicate monitoring request ignored", extra={"run_key": run_key})
        return {**run_summary(conn, run), "duplicate": True}

    tlist = targets(conn, tenant, scraper.mode, product_ids)
    rules = load_rules(conn)
    ok = failed = opened = reopened = resolved = 0
    for t in tlist:
        try:
            snap_ok, counts = _process_target(conn, tenant, run, t, scraper, rules)
        except Exception as exc:   # one bad product must not abort the run
            log.exception("target processing crashed", extra={"run_key": run_key, "product_id": t["product_id"]})
            _store_failed_snapshot(conn, tenant, run, t, scraper.mode, f"internal error: {exc!r}")
            snap_ok, counts = False, {}
        ok += snap_ok
        failed += (not snap_ok)
        opened += counts.get("opened", 0)
        reopened += counts.get("reopened", 0)
        resolved += counts.get("resolved", 0)

    status = "success" if failed == 0 and ok > 0 else ("failed" if ok == 0 and failed > 0 else ("partial" if failed else "success"))
    if not tlist:
        status = "success"
    with tx(conn):
        conn.execute("""UPDATE monitoring_runs SET status=?, finished_at=?, targets=?, snapshots_ok=?, snapshots_failed=?,
                        findings_opened=?, findings_reopened=?, findings_resolved=? WHERE id=?""",
                     (status, utcnow(), len(tlist), ok, failed, opened, reopened, resolved, run["id"]))
    run = one(conn.execute("SELECT * FROM monitoring_runs WHERE id=?", (run["id"],)))
    log.info("monitoring run finished", extra={"run_key": run_key, "status": status, "ok": ok, "failed": failed})
    return {**run_summary(conn, run), "duplicate": False}


def run_summary(conn, run: dict) -> dict[str, Any]:
    return {k: run[k] for k in ("id", "run_key", "trigger", "mode", "status", "started_at", "finished_at", "targets",
                                "snapshots_ok", "snapshots_failed", "findings_opened", "findings_reopened",
                                "findings_resolved", "error")}


def _store_failed_snapshot(conn, tenant, run, t, mode, error: str) -> int:
    with tx(conn):
        cur = conn.execute("""INSERT OR IGNORE INTO evidence_snapshots
            (tenant_id, product_id, source_id, run_id, observed_at, status, mode, url, error)
            VALUES (?,?,?,?,?, 'failed', ?, ?, ?)""", (tenant, t["product_id"], t["source_id"], run["id"], utcnow(), mode, t["url"], error[:500]))
        return cur.lastrowid


def _process_target(conn, tenant, run, t, scraper, rules) -> tuple[bool, dict]:
    mode = scraper.mode
    try:
        res = scraper.scrape(t["url"])
    except ScrapeError as exc:
        # Failed extraction: record the failure, touch NOTHING else (findings stay as they were, last good snapshot stays).
        _store_failed_snapshot(conn, tenant, run, t, mode, str(exc))
        log.warning("extraction failed", extra={"product_id": t["product_id"], "err": str(exc)})
        return False, {}

    page_error = validate_scrape(res.status_code, res.markdown)
    if page_error:
        _store_failed_snapshot(conn, tenant, run, t, mode, f"extraction quality check failed: {page_error}")
        return False, {}

    extraction = extract_product(res.markdown, res.title)
    quality = assess_quality(extraction)
    observed_at = utcnow()

    product = one(conn.execute("SELECT * FROM products WHERE id=?", (t["product_id"],)))
    company = one(conn.execute("SELECT * FROM companies WHERE id=?", (t["company_id"],)))
    source = one(conn.execute("SELECT * FROM product_sources WHERE id=?", (t["source_id"],)))
    label = label_dict(one(conn.execute("SELECT * FROM approved_label_versions WHERE product_id=? AND is_current=1", (product["id"],))))
    identity = resolve_identity(product, source, label, extraction, rules["identity"]["params"].get("name_similarity_floor", 0.5))
    outcomes = evaluate(extraction, res.markdown, identity, label, rules)
    regs = [dict(r, affected_categories=jload(r["affected_categories_json"], [])) for r in
            rows(conn.execute("SELECT * FROM regulatory_updates WHERE tenant_id=? AND review_status='REVIEWED'", (tenant,)))]
    outcomes += regulatory_outcomes(product.get("category"), regs, date.today())

    with tx(conn):                                   # snapshot + evaluations + findings + outbox: one atomic unit
        cur = conn.execute("""INSERT INTO evidence_snapshots
            (tenant_id, product_id, source_id, run_id, observed_at, status, mode, url, extraction_json, quality_json,
             completeness, content_hash, raw_content)
            VALUES (?,?,?,?,?, 'ok', ?, ?, ?, ?, ?, ?, ?)""",
            (tenant, product["id"], source["id"], run["id"], observed_at, mode, source["url"], jdump(extraction),
             jdump({**quality, "identity": {"status": identity.status, "reasons": identity.reasons, "signals": identity.signals}}),
             quality["completeness"], content_hash(res.markdown), res.markdown))
        snapshot = {"id": cur.lastrowid, "product_id": product["id"], "observed_at": observed_at, "url": source["url"], "mode": mode}
        findings_service.record_evaluations(conn, tenant, snapshot, label["id"] if label else None, outcomes)
        counts = findings_service.apply_outcomes(conn, tenant, snapshot, product, company, outcomes)
    return True, counts


# --------------------------------------------------------------------------- retrospective evaluation

def retrospective_evaluate(conn, tenant: str, snapshot_id: int, rule_versions: dict[str, int] | None = None) -> list[dict]:
    """Re-run the engine on a STORED snapshot with (possibly newer) rules. Results are stored as kind='retrospective'
    and never modify original evaluations, findings or notifications."""
    snap = one(conn.execute("SELECT * FROM evidence_snapshots WHERE id=? AND tenant_id=? AND status='ok'", (snapshot_id, tenant)))
    if not snap:
        raise LookupError("snapshot not found or not a successful extraction")
    extraction = jload(snap["extraction_json"], {})
    product = one(conn.execute("SELECT * FROM products WHERE id=?", (snap["product_id"],)))
    source = one(conn.execute("SELECT * FROM product_sources WHERE id=?", (snap["source_id"],)))
    orig = one(conn.execute("SELECT label_version_id FROM evaluations WHERE snapshot_id=? AND kind='original' LIMIT 1", (snapshot_id,)))
    label = label_dict(one(conn.execute("SELECT * FROM approved_label_versions WHERE id=?",
                                        (orig["label_version_id"] if orig else None,))))
    rules = load_rules(conn, rule_versions)
    identity = resolve_identity(product, source, label, extraction, rules["identity"]["params"].get("name_similarity_floor", 0.5))
    outcomes = evaluate(extraction, snap["raw_content"], identity, label, rules)
    with tx(conn):
        findings_service.record_evaluations(conn, tenant, dict(snap), label["id"] if label else None, outcomes, kind="retrospective")
    return [o.as_row() for o in outcomes]
