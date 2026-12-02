"""Tests 8, 9, 11, 14 + outbox, auth and URL-guard behaviour."""
import threading
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from backend.database.db import connect, jdump, utc_plus, utcnow
from backend.services import notification_service as ob
from backend.services.compliance_engine import regulatory_outcomes
from backend.services.http_utils import UnsafeURL, validate_source_url
from tests.conftest import TENANT, findings, outbox, p1_id, run, set_state


# 8 ---------------------------------------------------------------------------------------------
def test_08_duplicate_execution_does_not_duplicate_findings_or_events(conn):
    set_state(conn, "changed")
    first = run(conn, "same-key")
    assert first["duplicate"] is False and first["findings_opened"] == 2
    for _ in range(4):                                               # n8n retries the very same request 4 more times
        again = run(conn, "same-key")
        assert again["duplicate"] is True
    assert conn.execute("SELECT COUNT(*) FROM monitoring_runs WHERE run_key='same-key'").fetchone()[0] == 1
    assert len(findings(conn)) == 2 and len(outbox(conn)) == 2

    for i in range(5):                                               # five DIFFERENT executions observing the same discrepancy
        run(conn, f"later-{i}")
    assert len(findings(conn)) == 2                                  # logical findings unchanged
    assert len(outbox(conn)) == 2                                    # no new notification events
    assert conn.execute("SELECT COUNT(*) FROM finding_events WHERE event_type IN ('reobserved','value_changed')").fetchone()[0] >= 10


# 9 ---------------------------------------------------------------------------------------------
def test_09_concurrent_execution_respects_uniqueness(conn, dbpath):
    set_state(conn, "changed")
    errors, results = [], []

    def worker(key):
        c = connect(dbpath)
        try:
            results.append(run(c, key))
        except Exception as exc:        # pragma: no cover
            errors.append(repr(exc))
        finally:
            c.close()

    threads = [threading.Thread(target=worker, args=("race-key",)) for _ in range(6)] + \
              [threading.Thread(target=worker, args=(f"race-{i}",)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors
    assert conn.execute("SELECT COUNT(*) FROM monitoring_runs WHERE run_key='race-key'").fetchone()[0] == 1
    assert sum(1 for r in results if r["run_key"] == "race-key" and not r["duplicate"]) == 1
    assert len(findings(conn)) == 2                                  # UNIQUE(tenant, finding_key) held under contention
    assert len(outbox(conn)) == 2                                    # UNIQUE(tenant, dedupe_key) held


# 11 --------------------------------------------------------------------------------------------
def test_11_future_regulation_never_becomes_current_violation(conn):
    regs = [
        {"id": 1, "title": "Future FOP rule", "review_status": "REVIEWED", "status": "upcoming", "effective_date": "2099-01-01",
         "affected_categories": ["protein bar"], "source_url": "x"},
        {"id": 2, "title": "Unreviewed text", "review_status": "PENDING_REVIEW", "status": "upcoming", "effective_date": "2099-01-01",
         "affected_categories": ["protein bar"], "source_url": "x"},
        {"id": 3, "title": "Proposed", "review_status": "REVIEWED", "status": "proposed", "effective_date": None,
         "affected_categories": [], "source_url": "x"},
        {"id": 4, "title": "Dairy only", "review_status": "REVIEWED", "status": "upcoming", "effective_date": "2099-01-01",
         "affected_categories": ["milk and milk products"], "source_url": "x"},
    ]
    from datetime import date
    out = regulatory_outcomes("protein bar", regs, date(2026, 12, 1))
    assert {o.check_id: o.result for o in out} == {"reg:1": "UPCOMING_OBLIGATION", "reg:3": "UPCOMING_OBLIGATION"}   # unreviewed -> ignored
    assert not any(o.issues for o in out)

    conn.execute("""UPDATE regulatory_updates SET review_status='REVIEWED', effective_date='2099-01-01', status='upcoming'
                    WHERE source_type='press_report' AND title LIKE 'Supreme Court%'""")
    run(conn, "reg-1")
    assert findings(conn) == []                                      # a future regulation produced zero violations
    assert conn.execute("SELECT COUNT(*) FROM evaluations WHERE result='UPCOMING_OBLIGATION'").fetchone()[0] >= 1


def test_11b_regulatory_monitor_never_auto_marks_effective(conn):
    from backend.services.regulatory_monitor import check_regulatory
    res = check_regulatory(conn, TENANT)
    assert res["ok"] and len(res["new"]) == 2
    for r in conn.execute("SELECT status, review_status, effective_date FROM regulatory_updates WHERE mode='demo'"):
        assert r["review_status"] == "PENDING_REVIEW" and r["effective_date"] is None and r["status"] in ("proposed", "requires_verification")
    assert check_regulatory(conn, TENANT)["new"] == []               # re-running detects nothing new (idempotent)
    assert findings(conn) == []


def test_11c_cannot_mark_effective_without_date_via_api(conn, dbpath):
    from backend.main import app
    with TestClient(app) as c:
        h = {"Authorization": "Bearer test-token"}
        rid = c.get("/regulations", headers=h).json()["regulations"][0]["id"]
        assert c.patch(f"/regulations/{rid}", json={"status": "effective"}, headers=h).status_code == 422
        assert c.patch(f"/regulations/{rid}", json={"review_status": "REVIEWED"}, headers=h).status_code == 422   # press source needs a note


# 14 --------------------------------------------------------------------------------------------
def test_14_notification_failure_remains_recoverable(conn):
    set_state(conn, "changed"); run(conn, "n-1")
    ev = ob.claim(conn, TENANT, limit=10)
    assert len(ev) == 2
    assert ob.claim(conn, TENANT) == []                              # claimed events are not handed out twice
    token = ev[0]["claim_token"]
    r = ob.ack(conn, TENANT, ev[0]["id"], token, "failed", "telegram 502", True)
    assert r["status"] == "PENDING"                                  # recoverable, scheduled for retry with backoff
    row = conn.execute("SELECT * FROM notification_outbox WHERE id=?", (ev[0]["id"],)).fetchone()
    assert row["next_attempt_at"] > utcnow() and row["last_error"] == "telegram 502"
    assert ob.claim(conn, TENANT) == []                              # backoff respected

    conn.execute("UPDATE notification_outbox SET next_attempt_at=? WHERE id=?", (utc_plus(-1), ev[0]["id"]))
    again = ob.claim(conn, TENANT)
    assert [e["id"] for e in again] == [ev[0]["id"]] and again[0]["attempt"] == 2
    assert ob.ack(conn, TENANT, again[0]["id"], again[0]["claim_token"], "sent", provider_message_id="42")["status"] == "SENT"
    # a stale token can never ack
    with pytest.raises(ob.AckError):
        ob.ack(conn, TENANT, ev[1]["id"], "wrong", "sent")


def test_14b_backoff_grows_and_dead_letters(conn, monkeypatch):
    monkeypatch.setenv("OUTBOX_MAX_ATTEMPTS", "3")
    set_state(conn, "changed"); run(conn, "n-2")
    waits = []
    for _ in range(3):
        conn.execute("UPDATE notification_outbox SET next_attempt_at=? WHERE status='PENDING'", (utc_plus(-1),))
        e = ob.claim(conn, TENANT, limit=1)[0]
        ob.ack(conn, TENANT, e["id"], e["claim_token"], "failed", "boom", True)
        row = conn.execute("SELECT status, next_attempt_at FROM notification_outbox WHERE id=?", (e["id"],)).fetchone()
        waits.append(row["status"])
    assert waits[:2] == ["PENDING", "PENDING"] and waits[2] == "DEAD"          # bounded retries


def test_14c_lease_expiry_reclaims_crashed_worker(conn):
    set_state(conn, "changed"); run(conn, "n-3")
    ob.claim(conn, TENANT, limit=10, worker="crashed")
    conn.execute("UPDATE notification_outbox SET claimed_at=? WHERE status='CLAIMED'", (utc_plus(-10_000),))
    assert len(ob.claim(conn, TENANT, worker="healthy")) == 2        # at-least-once: crashed worker's events are re-offered


def test_outbox_and_finding_written_atomically(conn):
    set_state(conn, "changed"); run(conn, "atomic")
    for f in findings(conn):
        assert any(o["finding_id"] == f["id"] for o in outbox(conn))


def test_deliver_local_labels_itself_as_not_n8n(conn):
    set_state(conn, "changed"); run(conn, "dl-1")
    res = ob.deliver_local(conn, TENANT, fail_next=1)
    assert res == {"claimed": 2, "sent": 1, "failed": 1}
    via = conn.execute("SELECT delivered_via FROM notification_outbox WHERE status='SENT'").fetchone()[0]
    assert "not n8n" in via


# security --------------------------------------------------------------------------------------
def test_auth_required_everywhere_but_health(dbpath):
    from backend.main import app
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        for path in ("/findings", "/products", "/companies", "/dashboard/stats", "/regulations", "/monitor/runs"):
            assert c.get(path).status_code == 401
            assert c.get(path, headers={"Authorization": "Bearer nope"}).status_code == 401
        assert c.post("/monitor/run", json={"run_key": "abc"}).status_code == 401
        assert c.get("/findings", headers={"Authorization": "Bearer test-token"}).status_code == 200


def test_live_mode_refuses_without_token(dbpath, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("BACKEND_API_TOKEN", "")
    from backend.main import app
    with TestClient(app) as c:
        assert c.get("/findings", headers={"Authorization": "Bearer demo-token"}).status_code == 503


def test_url_guard():
    bad = ["http://127.0.0.1/admin", "http://169.254.169.254/latest", "http://10.0.0.5/x", "file:///etc/passwd", "http://localhost:8000/",
           "https://user:pw@shop.example.com/", "http://[::1]/", "https://intranet.internal/x"]
    for u in bad:
        with pytest.raises(UnsafeURL):
            validate_source_url(u, resolve=False)
    with pytest.raises(UnsafeURL):
        validate_source_url("https://evil.com/p", company_domain="brand.com", resolve=False)
    with pytest.raises(UnsafeURL):
        validate_source_url("https://x.demo.example/p", demo_mode=False, resolve=False)          # demo hosts invalid in LIVE
    assert validate_source_url("https://shop.brand.com/p", company_domain="brand.com", resolve=False)
    with pytest.raises(UnsafeURL):
        validate_source_url("https://www.fssai.gov.in.evil.com/n", allowed_hosts=("fssai.gov.in",), resolve=False)


def test_tenant_isolation(conn):
    set_state(conn, "changed"); run(conn, "t-1")
    from backend.main import app
    with TestClient(app) as c:
        h = {"Authorization": "Bearer test-token", "X-Tenant-ID": "other-tenant"}
        assert c.get("/findings", headers=h).json()["findings"] == []
        assert c.get("/findings/1", headers=h).status_code == 404
        assert c.patch("/findings/1", json={"action": "resolve"}, headers=h).status_code == 404
