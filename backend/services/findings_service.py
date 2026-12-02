"""Persist evaluation outcomes and manage the finding lifecycle (OPEN -> UNDER_REVIEW -> RESOLVED, reopen on reappearance).

Everything for one snapshot happens in ONE transaction: evaluations, finding upserts, finding events and outbox events
are committed atomically or not at all.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from backend.database.db import jdump, one, rows, tx, utcnow
from backend.rules.definitions import ENGINE_VERSION
from backend.services import notification_service as outbox
from backend.services.compliance_engine import Issue, Outcome


def finding_ref(fid: int) -> str:
    return f"CW-{fid:05d}"


def _event(conn, tenant, finding_id, etype, frm, to, actor, note, snapshot_id):
    conn.execute("""INSERT INTO finding_events (tenant_id, finding_id, event_type, from_status, to_status, actor, note, snapshot_id, at)
                    VALUES (?,?,?,?,?,?,?,?,?)""", (tenant, finding_id, etype, frm, to, actor, note, snapshot_id, utcnow()))


def record_evaluations(conn, tenant: str, snapshot: dict, label_id: int | None, outcomes: list[Outcome],
                       kind: str = "original") -> None:
    for o in outcomes:
        conn.execute(
            """INSERT OR IGNORE INTO evaluations
               (tenant_id, snapshot_id, product_id, check_id, rule_version, engine_version, label_version_id,
                result, expected, observed, detail_json, kind, evaluated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (tenant, snapshot["id"], snapshot["product_id"], o.check_id, o.rule_version, ENGINE_VERSION, label_id,
             o.result, o.expected, o.observed, jdump(o.detail), kind, utcnow()))


def apply_outcomes(conn, tenant: str, snapshot: dict, product: dict, company: dict, outcomes: list[Outcome],
                   actor: str = "system") -> dict[str, int]:
    """Caller must hold an open transaction."""
    counts = {"opened": 0, "reopened": 0, "resolved": 0}
    for o in outcomes:
        if o.check_id.startswith("reg:"):
            continue
        present_subkeys = set()
        for issue in o.issues:
            present_subkeys.add(issue.subkey)
            _upsert_finding(conn, tenant, snapshot, product, company, o, issue, counts, actor)
        if o.definitive:
            # Resolve only on a definitive, identity-verified observation: failed/partial extractions never get here.
            for f in rows(conn.execute(
                    "SELECT * FROM findings WHERE tenant_id=? AND product_id=? AND check_id=? AND status!='RESOLVED'",
                    (tenant, product["id"], o.check_id))):
                if f["subkey"] not in present_subkeys:
                    conn.execute("UPDATE findings SET status='RESOLVED', resolved_at=?, last_observed_at=? WHERE id=?",
                                 (utcnow(), snapshot["observed_at"], f["id"]))
                    _event(conn, tenant, f["id"], "resolved", f["status"], "RESOLVED", "system:verified-correction",
                           "A later complete, identity-verified observation no longer shows the discrepancy.", snapshot["id"])
                    counts["resolved"] += 1
    return counts


def _upsert_finding(conn, tenant, snapshot, product, company, o: Outcome, issue: Issue, counts, actor):
    key = f"{product['id']}:{o.check_id}" + (f":{issue.subkey}" if issue.subkey else "")
    evidence = {**issue.evidence, "snapshot_id": snapshot["id"], "observed_at": snapshot["observed_at"]}
    existing = one(conn.execute("SELECT * FROM findings WHERE tenant_id=? AND finding_key=?", (tenant, key)))
    now = utcnow()
    if existing is None:
        cur = conn.execute(
            """INSERT INTO findings (tenant_id, finding_key, product_id, check_id, subkey, category, severity, summary,
                  rule_ref, rule_version, expected, observed, evidence_json, source_url, observed_at, last_snapshot_id,
                  recommended_action, status, open_count, first_detected_at, last_observed_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'OPEN', 1, ?, ?)""",
            (tenant, key, product["id"], o.check_id, issue.subkey, issue.category, issue.severity, issue.summary,
             o.check_id, o.rule_version, issue.expected, issue.observed, jdump(evidence), snapshot["url"],
             snapshot["observed_at"], snapshot["id"], issue.action, now, snapshot["observed_at"]))
        fid = cur.lastrowid
        _event(conn, tenant, fid, "opened", None, "OPEN", actor, issue.summary, snapshot["id"])
        _notify(conn, tenant, fid, "finding_opened", 1, product, company, issue, snapshot)
        counts["opened"] += 1
        return
    fid = existing["id"]
    if existing["status"] == "RESOLVED":
        conn.execute("""UPDATE findings SET status='OPEN', open_count=open_count+1, resolved_at=NULL, category=?, severity=?,
                        summary=?, expected=?, observed=?, evidence_json=?, source_url=?, observed_at=?, last_snapshot_id=?,
                        rule_version=?, last_observed_at=? WHERE id=?""",
                     (issue.category, issue.severity, issue.summary, issue.expected, issue.observed, jdump(evidence),
                      snapshot["url"], snapshot["observed_at"], snapshot["id"], o.rule_version, snapshot["observed_at"], fid))
        _event(conn, tenant, fid, "reopened", "RESOLVED", "OPEN", actor, "Discrepancy reappeared after resolution.", snapshot["id"])
        _notify(conn, tenant, fid, "finding_reopened", existing["open_count"] + 1, product, company, issue, snapshot)
        counts["reopened"] += 1
        return
    changed = (existing["observed"] != issue.observed)
    conn.execute("""UPDATE findings SET observed=?, evidence_json=?, observed_at=?, last_snapshot_id=?, last_observed_at=?,
                    summary=?, category=?, expected=? WHERE id=?""",
                 (issue.observed, jdump(evidence), snapshot["observed_at"], snapshot["id"], snapshot["observed_at"],
                  issue.summary, issue.category, issue.expected, fid))
    if changed:
        _event(conn, tenant, fid, "value_changed", existing["status"], existing["status"], actor,
               f"Observed value changed: {existing['observed']} -> {issue.observed}", snapshot["id"])
    else:
        _event(conn, tenant, fid, "reobserved", existing["status"], existing["status"], actor, "Same discrepancy observed again.",
               snapshot["id"])


def _notify(conn, tenant, fid, kind, open_count, product, company, issue, snapshot):
    payload = {"finding_id": fid, "finding_ref": finding_ref(fid), "company": company["name"], "product": product["name"],
               "summary": issue.summary, "expected": issue.expected, "observed": issue.observed,
               "source_url": snapshot["url"], "observed_at": snapshot["observed_at"], "severity": issue.severity,
               "data_mode": snapshot["mode"]}
    payload["message"] = (("[DEMO DATA — fictional company] " if snapshot["mode"] == "demo" else "") +
                          outbox.format_message(kind, payload))
    outbox.enqueue(conn, tenant, f"finding:{fid}:open:{open_count}", kind, payload, fid)


# --------------------------------------------------------------------------- human actions

TRANSITIONS = {
    ("OPEN", "acknowledge"): "UNDER_REVIEW",
    ("UNDER_REVIEW", "acknowledge"): "UNDER_REVIEW",
    ("OPEN", "resolve"): "RESOLVED",
    ("UNDER_REVIEW", "resolve"): "RESOLVED",
    ("RESOLVED", "reopen"): "OPEN",
}


def human_action(conn, tenant: str, finding_id: int, action: str, actor: str, note: str | None) -> dict[str, Any]:
    with tx(conn):
        f = one(conn.execute("SELECT * FROM findings WHERE id=? AND tenant_id=?", (finding_id, tenant)))
        if not f:
            raise LookupError("finding not found")
        new = TRANSITIONS.get((f["status"], action))
        if not new:
            raise ValueError(f"cannot '{action}' a finding that is {f['status']}")
        if action == "reopen":
            conn.execute("UPDATE findings SET status='OPEN', open_count=open_count+1, resolved_at=NULL WHERE id=?", (finding_id,))
        else:
            conn.execute("UPDATE findings SET status=?, resolved_at=? WHERE id=?",
                         (new, utcnow() if new == "RESOLVED" else None, finding_id))
        _event(conn, tenant, finding_id, {"acknowledge": "acknowledged", "resolve": "resolved", "reopen": "reopened"}[action],
               f["status"], new, actor, note, None)
        return one(conn.execute("SELECT * FROM findings WHERE id=?", (finding_id,)))
