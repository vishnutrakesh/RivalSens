"""Read-side queries: dashboard stats, product views, weekly report, system health. Mode-aware: demo and live data never mix."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.config import Settings
from backend.database.db import jload, one, rows, utcnow
from backend.services.findings_service import finding_ref

LIVE_STATUS = ("proposed", "announced", "upcoming")


def mc(mode: str) -> str:
    return "c.data_source = 'demo'" if mode == "demo" else "c.data_source != 'demo'"


def dashboard_stats(conn: sqlite3.Connection, tenant: str, mode: str) -> dict[str, Any]:
    q = lambda sql, *a: conn.execute(sql, a).fetchone()[0]
    base = f"FROM products p JOIN companies c ON c.id=p.company_id WHERE p.tenant_id=? AND {mc(mode)}"
    companies = q(f"""SELECT COUNT(DISTINCT c.id) FROM companies c JOIN products p ON p.company_id=c.id
                      JOIN product_sources s ON s.product_id=p.id AND s.active=1
                      WHERE c.tenant_id=? AND c.confirmed=1 AND {mc(mode)}""", tenant)
    products = q(f"SELECT COUNT(*) {base} AND p.active=1 AND EXISTS (SELECT 1 FROM product_sources s WHERE s.product_id=p.id AND s.active=1)", tenant)
    fbase = f"""FROM findings f JOIN products p ON p.id=f.product_id JOIN companies c ON c.id=p.company_id
                WHERE f.tenant_id=? AND {mc(mode)}"""
    open_n = q(f"SELECT COUNT(*) {fbase} AND f.status IN ('OPEN','UNDER_REVIEW')", tenant)
    resolved_n = q(f"SELECT COUNT(*) {fbase} AND f.status='RESOLVED'", tenant)
    upcoming = q(f"""SELECT COUNT(*) FROM regulatory_updates WHERE tenant_id=? AND status IN ('proposed','announced','upcoming')
                     AND mode IN (?, 'reference')""", tenant, mode)
    runs = rows(conn.execute("SELECT * FROM monitoring_runs WHERE tenant_id=? AND mode=? ORDER BY id DESC LIMIT 10", (tenant, mode)))
    health = {"state": "no_runs", "runs_considered": len(runs), "success": 0, "partial": 0, "failed": 0}
    for r in runs:
        if r["status"] in ("success", "partial", "failed"):
            health[r["status"]] += 1
    if runs:
        last = next((r for r in runs if r["status"] != "running"), None)
        health["state"] = {"success": "healthy", "partial": "degraded", "failed": "failing"}.get(last["status"] if last else "", "no_runs")
    last_ok = one(conn.execute("SELECT run_key, finished_at, trigger FROM monitoring_runs WHERE tenant_id=? AND mode=? AND status='success' ORDER BY id DESC LIMIT 1", (tenant, mode)))
    pending = q("SELECT COUNT(*) FROM notification_outbox WHERE tenant_id=? AND status IN ('PENDING','CLAIMED')", tenant)
    activity = []
    for e in rows(conn.execute(f"""SELECT e.at, e.event_type, e.note, e.actor, f.id AS fid, p.name AS product
        FROM finding_events e JOIN findings f ON f.id=e.finding_id JOIN products p ON p.id=f.product_id JOIN companies c ON c.id=p.company_id
        WHERE e.tenant_id=? AND {mc(mode)} ORDER BY e.id DESC LIMIT 8""", (tenant,))):
        activity.append({"at": e["at"], "kind": "finding", "title": f"{finding_ref(e['fid'])} {e['event_type']}", "detail": f"{e['product']} — {e['note'] or ''}"})
    for r in runs[:5]:
        activity.append({"at": r["started_at"], "kind": "run", "title": f"Run {r['run_key']} {r['status']}",
                         "detail": f"{r['snapshots_ok']} ok · {r['snapshots_failed']} failed · {r['findings_opened']} opened"})
    activity.sort(key=lambda a: a["at"], reverse=True)
    return {"mode": mode, "companies_monitored": companies, "products_monitored": products, "open_findings": open_n,
            "resolved_findings": resolved_n, "upcoming_regulatory": upcoming, "monitoring_health": health,
            "last_successful_run": last_ok, "pending_notifications": pending, "recent_activity": activity[:10]}


def product_views(conn, tenant: str, mode: str, product_id: int | None = None) -> list[dict[str, Any]]:
    sql = f"""SELECT p.*, c.name AS company_name, c.id AS company_id_ref, c.data_source FROM products p
              JOIN companies c ON c.id=p.company_id WHERE p.tenant_id=? AND {mc(mode)}"""
    args: list[Any] = [tenant]
    if product_id:
        sql += " AND p.id=?"
        args.append(product_id)
    out = []
    for p in rows(conn.execute(sql + " ORDER BY c.name, p.name", args)):
        src = rows(conn.execute("SELECT * FROM product_sources WHERE product_id=? AND active=1", (p["id"],)))
        label = one(conn.execute("SELECT * FROM approved_label_versions WHERE product_id=? AND is_current=1", (p["id"],)))
        if label:
            label["approved_claims"] = jload(label["approved_claims_json"], [])
        latest = one(conn.execute("SELECT id, observed_at, status, error, mode FROM evidence_snapshots WHERE product_id=? ORDER BY id DESC LIMIT 1", (p["id"],)))
        last_ok = one(conn.execute("SELECT * FROM evidence_snapshots WHERE product_id=? AND status='ok' ORDER BY id DESC LIMIT 1", (p["id"],)))
        results = {}
        if last_ok:
            for e in rows(conn.execute("SELECT check_id, result, expected, observed, rule_version FROM evaluations WHERE snapshot_id=? AND kind='original'", (last_ok["id"],))):
                results[e["check_id"]] = e
        stale = bool(latest and latest["status"] == "failed")
        out.append({
            **p, "sources": src, "approved_label": label,
            "latest_attempt": latest, "last_successful": ({"snapshot_id": last_ok["id"], "observed_at": last_ok["observed_at"], "mode": last_ok["mode"],
                                                          "extraction": jload(last_ok["extraction_json"], {}), "quality": jload(last_ok["quality_json"], {})} if last_ok else None),
            "evidence_state": "never_observed" if not latest else ("stale_last_extraction_failed" if stale else "current"),
            "latest_results": results,
        })
    return out


def weekly_report(conn, tenant: str, mode: str, days: int = 7) -> dict[str, Any]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    stats = dashboard_stats(conn, tenant, mode)
    fq = f"""SELECT f.*, p.name AS product, c.name AS company FROM findings f JOIN products p ON p.id=f.product_id
             JOIN companies c ON c.id=p.company_id WHERE f.tenant_id=? AND {mc(mode)}"""
    new = rows(conn.execute(fq + " AND f.first_detected_at>=? ORDER BY f.id", (tenant, since)))
    res = rows(conn.execute(fq + " AND f.resolved_at>=? ORDER BY f.id", (tenant, since)))
    unres = rows(conn.execute(fq + " AND f.status!='RESOLVED' ORDER BY f.id", (tenant,)))
    runs = rows(conn.execute("SELECT status, COUNT(*) AS n FROM monitoring_runs WHERE tenant_id=? AND mode=? AND started_at>=? GROUP BY status", (tenant, mode, since)))
    regs = rows(conn.execute("SELECT title, status, review_status, source_url FROM regulatory_updates WHERE tenant_id=? AND first_seen_at>=? AND mode IN (?, 'reference')", (tenant, since, mode)))
    line = lambda f: f"• {finding_ref(f['id'])} {f['company']} / {f['product']}: {f['summary']} (expected {f['expected']}; observed {f['observed']}; last observed {f['last_observed_at']}; status {f['status']})"
    parts = [f"RivalSens weekly report — {'DEMO DATA (fictional)' if mode == 'demo' else 'LIVE'} — last {days} days",
             f"Runs: " + (", ".join(f"{r['n']} {r['status']}" for r in runs) or "none recorded"),
             f"Open/under review: {stats['open_findings']} · Resolved (all time): {stats['resolved_findings']} · Pending notifications: {stats['pending_notifications']}",
             "", f"New findings ({len(new)}):"] + ([line(f) for f in new] or ["• none"]) + \
            ["", f"Resolved this week ({len(res)}):"] + ([line(f) for f in res] or ["• none"]) + \
            ["", f"Still unresolved ({len(unres)}):"] + ([line(f) for f in unres] or ["• none"]) + \
            ["", f"Regulatory items first seen ({len(regs)}):"] + ([f"• {r['title']} [{r['status']}, {r['review_status']}]" for r in regs] or ["• none"]) + \
            ["", "Automated flags for human review — not legal determinations."]
    text = "\n".join(parts)
    return {"mode": mode, "window_days": days, "since": since, "generated_at": utcnow(), "stats": stats,
            "new_findings": [finding_ref(f["id"]) for f in new], "resolved_findings": [finding_ref(f["id"]) for f in res],
            "unresolved_findings": [finding_ref(f["id"]) for f in unres], "text": text[:3800]}


def service_health(conn, s: Settings, name: str, configured: bool) -> dict[str, Any]:
    last = rows(conn.execute("SELECT ok, status_code, error, at FROM api_call_log WHERE service=? ORDER BY id DESC LIMIT 20", (name,)))
    return {"configured": configured, "calls_logged": len(last),
            "last_call": last[0] if last else None,
            "recent_success_rate": (round(sum(r["ok"] for r in last) / len(last), 2) if last else None)}
