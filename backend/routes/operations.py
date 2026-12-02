"""Monitoring, findings, regulations, notifications."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.config import Settings
from backend.database.db import jload, one, rows, tx, utcnow
from backend.deps import get_conn, require_auth, settings_dep, tenant
from backend.models.schemas import AckRequest, ClaimRequest, FindingPatch, MonitorRunRequest, RegulationPatch
from backend.services import findings_service, monitor, notification_service as outbox
from backend.services.regulatory_monitor import check_regulatory
from backend.services.reporting import mc

router = APIRouter(dependencies=[Depends(require_auth)])


# ---------------------------------------------------------------- monitoring
@router.get("/monitor/targets", tags=["monitoring"])
def monitor_targets(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    """Active monitoring targets for the CURRENT mode (what n8n iterates over)."""
    return {"mode": s.mode, "targets": monitor.targets(conn, t, s.mode)}


@router.post("/monitor/run", tags=["monitoring"])
def monitor_run(body: MonitorRunRequest, conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    """Idempotent: the same run_key never processes twice (response has duplicate=true)."""
    return monitor.run_monitoring(conn, t, body.run_key, body.product_ids, body.trigger, s)


@router.get("/monitor/runs", tags=["monitoring"])
def monitor_runs(limit: int = Query(25, ge=1, le=200), conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    return {"mode": s.mode, "runs": rows(conn.execute("SELECT * FROM monitoring_runs WHERE tenant_id=? AND mode=? ORDER BY id DESC LIMIT ?", (t, s.mode, limit)))}


@router.post("/snapshots/{snapshot_id}/reevaluate", tags=["monitoring"])
def reevaluate(snapshot_id: int, conn=Depends(get_conn), t: str = Depends(tenant)):
    """Retrospective evaluation with the current rules; stored separately, never alters originals or findings."""
    try:
        return {"kind": "retrospective", "outcomes": monitor.retrospective_evaluate(conn, t, snapshot_id)}
    except LookupError as exc:
        raise HTTPException(404, str(exc))


# ---------------------------------------------------------------- findings
@router.get("/findings", tags=["findings"])
def list_findings(company_id: int | None = None, product_id: int | None = None, status: str | None = None,
                  severity: str | None = None, category: str | None = None, limit: int = Query(200, le=500),
                  conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    sql = f"""SELECT f.*, p.name AS product, c.name AS company, c.id AS company_id FROM findings f
              JOIN products p ON p.id=f.product_id JOIN companies c ON c.id=p.company_id WHERE f.tenant_id=? AND {mc(s.mode)}"""
    args: list = [t]
    for col, val in (("c.id", company_id), ("p.id", product_id), ("f.status", status), ("f.severity", severity), ("f.category", category)):
        if val is not None:
            sql += f" AND {col}=?"
            args.append(val)
    out = rows(conn.execute(sql + " ORDER BY CASE f.status WHEN 'OPEN' THEN 0 WHEN 'UNDER_REVIEW' THEN 1 ELSE 2 END, f.id DESC LIMIT ?", (*args, limit)))
    for f in out:
        f["ref"] = findings_service.finding_ref(f["id"])
        f["evidence"] = jload(f.pop("evidence_json"), {})
    return {"mode": s.mode, "findings": out}


@router.get("/findings/{finding_id}", tags=["findings"])
def get_finding(finding_id: int, conn=Depends(get_conn), t: str = Depends(tenant)):
    f = one(conn.execute("""SELECT f.*, p.name AS product, c.name AS company FROM findings f JOIN products p ON p.id=f.product_id
                            JOIN companies c ON c.id=p.company_id WHERE f.id=? AND f.tenant_id=?""", (finding_id, t)))
    if not f:
        raise HTTPException(404, "finding not found")
    f["ref"] = findings_service.finding_ref(f["id"])
    f["evidence"] = jload(f.pop("evidence_json"), {})
    f["events"] = rows(conn.execute("SELECT * FROM finding_events WHERE finding_id=? ORDER BY id", (finding_id,)))
    f["history"] = rows(conn.execute("""SELECT e.snapshot_id, s.observed_at, s.status AS snapshot_status, e.result, e.expected, e.observed, e.rule_version
                                        FROM evaluations e JOIN evidence_snapshots s ON s.id=e.snapshot_id
                                        WHERE e.product_id=? AND e.check_id=? AND e.kind='original' ORDER BY e.id DESC LIMIT 25""",
                                     (f["product_id"], f["check_id"])))
    return f


@router.patch("/findings/{finding_id}", tags=["findings"])
def patch_finding(finding_id: int, body: FindingPatch, conn=Depends(get_conn), t: str = Depends(tenant)):
    try:
        return findings_service.human_action(conn, t, finding_id, body.action, body.actor, body.note)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


# ---------------------------------------------------------------- regulations
def _reg(r: dict) -> dict:
    r["affected_categories"] = jload(r.pop("affected_categories_json"), [])
    return r


@router.get("/regulations", tags=["regulations"])
def list_regulations(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    items = rows(conn.execute("""SELECT * FROM regulatory_updates WHERE tenant_id=? AND mode IN (?, 'reference')
                                 ORDER BY COALESCE(notification_date, first_seen_at) DESC""", (t, s.mode)))
    return {"mode": s.mode, "regulations": [_reg(r) for r in items]}


@router.post("/regulations/check", tags=["regulations"])
def regulations_check(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    return check_regulatory(conn, t, s)


@router.patch("/regulations/{reg_id}", tags=["regulations"])
def patch_regulation(reg_id: int, body: RegulationPatch, conn=Depends(get_conn), t: str = Depends(tenant)):
    """Human review. Only REVIEWED items can ever surface as UPCOMING_OBLIGATION; nothing here creates findings."""
    cur = one(conn.execute("SELECT * FROM regulatory_updates WHERE id=? AND tenant_id=?", (reg_id, t)))
    if not cur:
        raise HTTPException(404, "regulatory item not found")
    changes = body.model_dump(exclude_none=True)
    if changes.get("status") == "effective" and not (changes.get("effective_date") or cur["effective_date"]):
        raise HTTPException(422, "cannot mark a development 'effective' without an established effective date")
    if changes.get("review_status") == "REVIEWED" and cur["source_type"] != "official" and not changes.get("verification_note"):
        raise HTTPException(422, "non-official sources need a verification_note describing the primary source you checked")
    if changes:
        sets = ", ".join(f"{k}=?" for k in changes)
        with tx(conn):
            conn.execute(f"UPDATE regulatory_updates SET {sets} WHERE id=?", (*changes.values(), reg_id))
    return _reg(one(conn.execute("SELECT * FROM regulatory_updates WHERE id=?", (reg_id,))))


# ---------------------------------------------------------------- notifications
@router.post("/notifications/claim", tags=["notifications"])
def notifications_claim(body: ClaimRequest, conn=Depends(get_conn), t: str = Depends(tenant)):
    """Atomically claim due events (at-least-once delivery; lease-based). Callers must ack each event."""
    return {"events": outbox.claim(conn, t, body.limit, body.worker, body.event_types)}


@router.post("/notifications/{event_id}/ack", tags=["notifications"])
def notifications_ack(event_id: int, body: AckRequest, conn=Depends(get_conn), t: str = Depends(tenant)):
    try:
        return outbox.ack(conn, t, event_id, body.claim_token, body.outcome, body.error, body.retryable, body.provider_message_id)
    except outbox.AckError as exc:
        raise HTTPException(exc.status, exc.detail)


@router.get("/notifications", tags=["notifications"])
def notifications_list(status: str | None = None, limit: int = Query(100, le=500), conn=Depends(get_conn), t: str = Depends(tenant)):
    sql, args = "SELECT * FROM notification_outbox WHERE tenant_id=?", [t]
    if status:
        sql += " AND status=?"
        args.append(status)
    items = rows(conn.execute(sql + " ORDER BY id DESC LIMIT ?", (*args, limit)))
    for i in items:
        i["payload"] = jload(i.pop("payload_json"), {})
    return {"notifications": items}


@router.post("/notifications/deliver-local", tags=["notifications"])
def notifications_deliver_local(fail_next: int = Query(0, ge=0, le=20), conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    """DEMO MODE ONLY stand-in for the n8n notification workflow (recorded as delivered_via='local_dispatcher')."""
    if not s.demo_mode:
        raise HTTPException(403, "local dispatcher exists for demos only; use the n8n notification workflow in LIVE MODE")
    return outbox.deliver_local(conn, t, fail_next)
