"""Health, dashboard, reports, demo controls, n8n integration."""
from __future__ import annotations

import sys
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

from backend.config import Settings, ROOT
from backend.database.db import one, rows, tx, utcnow
from backend.deps import get_conn, require_auth, settings_dep, tenant
from backend.models.schemas import DemoSet, Health, N8nExecutionReport
from backend.services.olostep import SCENARIO_STATES, get_demo_state, set_demo_state
from backend.services.reporting import dashboard_stats, service_health, weekly_report

VERSION = "1.0.0"
public = APIRouter()
router = APIRouter(dependencies=[Depends(require_auth)])


@public.get("/health", response_model=Health, tags=["system"])
def health(s: Settings = Depends(settings_dep)):
    """Unauthenticated liveness probe. Reveals only status and mode."""
    return Health(status="ok", mode=s.mode, version=VERSION, time=utcnow())


@router.get("/dashboard/stats", tags=["system"])
def stats(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    return dashboard_stats(conn, t, s.mode)


@router.get("/reports/weekly", tags=["system"])
def weekly(days: int = 7, conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    return weekly_report(conn, t, s.mode, max(1, min(days, 90)))


@router.get("/system/health", tags=["system"])
def system_health(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    """Measured facts only: configured flags, logged call outcomes, executions reported by n8n itself."""
    ex = rows(conn.execute("SELECT * FROM n8n_executions WHERE tenant_id=? ORDER BY id DESC LIMIT 15", (t,)))
    q = lambda st: conn.execute("SELECT COUNT(*) FROM notification_outbox WHERE tenant_id=? AND status=?", (t, st)).fetchone()[0]
    retrying = conn.execute("SELECT COUNT(*) FROM notification_outbox WHERE tenant_id=? AND status='PENDING' AND attempts>0", (t,)).fetchone()[0]
    failures = rows(conn.execute("""SELECT s.observed_at, s.url, s.error, p.name AS product FROM evidence_snapshots s JOIN products p ON p.id=s.product_id
                                    WHERE s.tenant_id=? AND s.status='failed' AND s.mode=? ORDER BY s.id DESC LIMIT 10""", (t, s.mode)))
    return {
        "mode": s.mode, "time": utcnow(), "database": "ok",
        "services": {"olostep": {**service_health(conn, s, "olostep", bool(s.olostep_api_key)), "role": "page extraction"},
                     "crustdata": {**service_health(conn, s, "crustdata", bool(s.crustdata_api_key)), "role": "company discovery"},
                     "n8n": {"reported_executions": len(ex),
                             "last_reported": ex[0] if ex else None, "role": "scheduling & delivery"}},
        "notifications": {"pending": q("PENDING"), "claimed": q("CLAIMED"), "sent": q("SENT"), "dead": q("DEAD"), "retrying": retrying},
        "monitoring_failures": failures, "n8n_executions": ex,
    }


@router.post("/system/n8n-executions", status_code=201, tags=["system"])
def report_n8n(body: N8nExecutionReport, conn=Depends(get_conn), t: str = Depends(tenant)):
    """Called by the n8n workflows themselves so executions are real records, not mock statistics."""
    with tx(conn):
        conn.execute("""INSERT INTO n8n_executions (tenant_id, workflow, execution_id, status, run_key, summary, reported_at) VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(tenant_id, workflow, execution_id) DO UPDATE SET status=excluded.status, summary=excluded.summary""",
                     (t, body.workflow, body.execution_id, body.status, body.run_key, body.summary, utcnow()))
    return {"ok": True}


@router.get("/demo/state", tags=["demo"])
def demo_state(conn=Depends(get_conn), s: Settings = Depends(settings_dep)):
    return {"enabled": s.demo_mode, "state": get_demo_state(conn) if s.demo_mode else None, "states": SCENARIO_STATES,
            "descriptions": {"baseline": "50 g, approved ingredients, no new claims", "changed": "45 g + new 'No Added Sugar' claim",
                             "corrected": "50 g restored, claim removed", "failure": "simulated extraction failure (HTTP 503)"}}


@router.post("/demo/state", tags=["demo"])
def demo_set(body: DemoSet, conn=Depends(get_conn), s: Settings = Depends(settings_dep)):
    if not s.demo_mode:
        raise HTTPException(403, "demo controls are disabled in LIVE MODE")
    with tx(conn):
        set_demo_state(conn, body.state)
    return {"state": body.state}


@router.post("/demo/advance", tags=["demo"])
def demo_advance(conn=Depends(get_conn), s: Settings = Depends(settings_dep)):
    if not s.demo_mode:
        raise HTTPException(403, "demo controls are disabled in LIVE MODE")
    cur = get_demo_state(conn)
    nxt = SCENARIO_STATES[(SCENARIO_STATES.index(cur) + 1) % len(SCENARIO_STATES)]
    with tx(conn):
        set_demo_state(conn, nxt)
    return {"previous": cur, "state": nxt}


@router.post("/demo/reset", tags=["demo"])
def demo_reset(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    if not s.demo_mode:
        raise HTTPException(403, "demo controls are disabled in LIVE MODE")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from data.seed import reset_demo
    reset_demo(conn, t)
    return {"state": "baseline", "reset": True}
