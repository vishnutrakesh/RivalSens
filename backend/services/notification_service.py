"""Transactional notification outbox.

* Events are inserted in the SAME transaction as the finding change that caused them (atomic).
* `dedupe_key` is UNIQUE per tenant: re-detecting an open finding can never enqueue a second event.
* Delivery is AT-LEAST-ONCE: a worker claims events (atomic UPDATE under BEGIN IMMEDIATE), sends, then acks. If a worker
  dies after sending but before acking, the claim lease expires and the event is re-sent. Telegram/email offer no
  idempotency key, so exactly-once delivery is NOT claimed; duplicates are possible only in that crash window.
"""
from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from backend.config import get_settings
from backend.database.db import jdump, jload, one, rows, tx, utc_plus, utcnow
from backend.logging_setup import get_logger

log = get_logger("outbox")


def enqueue(conn: sqlite3.Connection, tenant: str, dedupe_key: str, event_type: str,
            payload: dict[str, Any], finding_id: int | None = None) -> bool:
    """Must be called inside an open transaction. Returns True if a new event was created."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO notification_outbox
           (tenant_id, dedupe_key, event_type, finding_id, payload_json, status, attempts, next_attempt_at, created_at)
           VALUES (?,?,?,?,?,'PENDING',0,?,?)""",
        (tenant, dedupe_key, event_type, finding_id, jdump(payload), utcnow(), utcnow()))
    return cur.rowcount == 1


def claim(conn: sqlite3.Connection, tenant: str, limit: int = 10, worker: str = "n8n",
          event_types: list[str] | None = None) -> list[dict[str, Any]]:
    s = get_settings()
    token = uuid.uuid4().hex
    now = utcnow()
    expired = utc_plus(-s.outbox_claim_lease)
    with tx(conn):
        type_sql, type_args = "", []
        if event_types:
            type_sql = f" AND event_type IN ({','.join('?' * len(event_types))})"
            type_args = list(event_types)
        ids = [r["id"] for r in conn.execute(
            f"""SELECT id FROM notification_outbox
                WHERE tenant_id=? AND attempts < ?{type_sql}
                  AND ((status='PENDING' AND next_attempt_at <= ?) OR (status='CLAIMED' AND claimed_at <= ?))
                ORDER BY id LIMIT ?""",
            (tenant, s.outbox_max_attempts, *type_args, now, expired, limit))]
        for i in ids:
            conn.execute("""UPDATE notification_outbox SET status='CLAIMED', claim_token=?, claimed_at=?, attempts=attempts+1
                            WHERE id=?""", (token, now, i))
        events = rows(conn.execute(
            f"SELECT * FROM notification_outbox WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id", ids)) if ids else []
    out = []
    for e in events:
        payload = jload(e["payload_json"], {})
        out.append({"id": e["id"], "claim_token": token, "event_type": e["event_type"], "attempt": e["attempts"],
                    "message": payload.get("message", ""), "payload": payload, "worker": worker})
    if out:
        log.info("outbox claimed", extra={"count": len(out), "worker": worker})
    return out


class AckError(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail


def ack(conn: sqlite3.Connection, tenant: str, event_id: int, claim_token: str, outcome: str,
        error: str | None = None, retryable: bool = True, provider_message_id: str | None = None,
        delivered_via: str = "n8n") -> dict[str, Any]:
    s = get_settings()
    with tx(conn):
        ev = one(conn.execute("SELECT * FROM notification_outbox WHERE id=? AND tenant_id=?", (event_id, tenant)))
        if not ev:
            raise AckError(404, "notification event not found")
        if ev["status"] == "SENT":
            return {"id": event_id, "status": "SENT", "note": "already acknowledged"}
        if ev["status"] != "CLAIMED" or ev["claim_token"] != claim_token:
            raise AckError(409, "claim token does not match an active claim (lease may have expired)")
        if outcome == "sent":
            conn.execute("""UPDATE notification_outbox SET status='SENT', sent_at=?, delivered_via=?, provider_message_id=?,
                            last_error=NULL, claim_token=NULL WHERE id=?""",
                         (utcnow(), delivered_via, provider_message_id, event_id))
            status = "SENT"
        else:
            dead = (not retryable) or ev["attempts"] >= s.outbox_max_attempts
            backoff = s.outbox_backoff_base * (2 ** max(0, ev["attempts"] - 1))
            conn.execute("""UPDATE notification_outbox SET status=?, last_error=?, next_attempt_at=?, claim_token=NULL
                            WHERE id=?""",
                         ("DEAD" if dead else "PENDING", (error or "delivery failed")[:500], utc_plus(backoff), event_id))
            status = "DEAD" if dead else "PENDING"
            log.warning("notification delivery failed", extra={"event_id": event_id, "attempts": ev["attempts"], "next": status})
    return {"id": event_id, "status": status, "attempts": ev["attempts"]}


def deliver_local(conn: sqlite3.Connection, tenant: str, fail_next: int = 0, limit: int = 20) -> dict[str, Any]:
    """DEMO-ONLY dispatcher standing in for the n8n notification workflow (clearly labelled in delivered_via).
    `fail_next` makes the first N deliveries fail so retry/recovery can be demonstrated."""
    events = claim(conn, tenant, limit=limit, worker="local_dispatcher")
    sent = failed = 0
    for e in events:
        if fail_next > 0:
            fail_next -= 1
            ack(conn, tenant, e["id"], e["claim_token"], "failed", "simulated delivery failure (demo)", True)
            failed += 1
        else:
            ack(conn, tenant, e["id"], e["claim_token"], "sent", provider_message_id="console",
                delivered_via="local_dispatcher (demo console — not n8n)")
            sent += 1
    return {"claimed": len(events), "sent": sent, "failed": failed}


def format_message(kind: str, p: dict[str, Any]) -> str:
    head = {"finding_opened": "RivalSens — potential discrepancy needs review",
            "finding_reopened": "RivalSens — discrepancy reappeared (finding reopened)"}[kind]
    return (f"{head}\n{p['company']} · {p['product']}\n{p['summary']}\n"
            f"Expected: {p['expected']}\nObserved: {p['observed']}\n"
            f"Observed at: {p['observed_at']}\nSource: {p['source_url']}\nFinding: {p['finding_ref']}\n"
            "This is an automated flag for human review, not a legal determination.")
