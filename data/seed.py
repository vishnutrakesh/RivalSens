"""Database seeding. Run:  python data/seed.py [--reset-demo]

* rules          – versioned check definitions (always)
* reference regs – real, *unverified-against-primary* regulatory developments, clearly labelled (always)
* demo data      – FICTIONAL companies/products/approved references (only when DEMO_MODE=true)
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import get_settings  # noqa: E402
from backend.database.db import connect, init_db, jdump, tx, utcnow  # noqa: E402
from backend.rules.definitions import RULES_V1  # noqa: E402
from backend.services.olostep import set_demo_state  # noqa: E402
from data.demo_catalog import COMPANIES, PRODUCTS  # noqa: E402

# Real developments found during research (see docs/REGULATORY_VERIFICATION.md). Both are SECONDARY-source only:
# the primary Supreme Court order / FSSAI gazette text could not be retrieved, so they stay PENDING_REVIEW.
REFERENCE_REGS = [
    {
        "title": "Supreme Court directs FSSAI to bring in front-of-pack warning labels for high sugar, saturated fat and salt",
        "source_url": "https://www.freepressjournal.in/india/sweet-salty-or-fatty-supreme-court-directs-fssai-to-introduce-prominent-food-warning-labels",
        "notification_date": "2026-11-26", "effective_date": None, "status": "announced",
        "categories": ["packaged foods"],
        "excerpt": "Paraphrased from press report dated 26 Nov 2026: the Supreme Court directed FSSAI to introduce separate hexagonal warning "
                   "labels on packaged foods with excessive sugar, saturated fat and salt. FSSAI told the Court it would first publish draft "
                   "amendment regulations for 60 days of stakeholder comments before final notification.",
        "impact": "Potentially relevant to protein bars and high-protein snacks (sugar / saturated fat / salt). NOT in force: no notified rule, "
                  "thresholds or mandatory date exist in the sources reviewed.",
        "note": "Secondary source (press). A second press tracker (foodos360.com, 26 Nov 2026) reports the same direction and that no "
                "notified FSSAI regulation yet requires warnings. Primary Supreme Court order and FSSAI notification NOT yet retrieved — verify before relying.",
    },
    {
        "title": "Food Safety and Standards (Labelling and Display) Second Amendment Regulations, 2026 (reported: standard logo on milk and milk products)",
        "source_url": "https://www.foodos360.com/blog/fssai-front-of-pack-warning-labels-status-tracker",
        "notification_date": "2026-11-06", "effective_date": None, "status": "requires_verification",
        "categories": ["milk and milk products"],
        "excerpt": "Paraphrased from a press tracker: reported as notified 6 Nov 2026 and gazetted 9 Nov 2026; reported to require a standard logo on "
                   "milk and milk products and NOT to introduce front-of-pack warnings. A 1 July 2028 effective date is reported but unconfirmed.",
        "impact": "Relevant only if you sell milk/dairy-based products (e.g. whey-based items — applicability must be checked against the notification text).",
        "note": "Single secondary source that itself says to read the notified text. Effective date deliberately left blank until verified against the Gazette.",
    },
]


def seed_rules(conn) -> None:
    with tx(conn):
        for r in RULES_V1:
            conn.execute("""INSERT OR IGNORE INTO rule_versions (check_id, version, title, description, params_json, source_note, active, created_at)
                            VALUES (?,?,?,?,?,?,1,?)""",
                         (r["check_id"], r["version"], r["title"], r["description"], jdump(r["params"]), r["source_note"], utcnow()))


def seed_reference_regs(conn, tenant: str) -> None:
    import hashlib
    with tx(conn):
        for r in REFERENCE_REGS:
            h = hashlib.sha256(jdump([r["title"], r["notification_date"]]).encode()).hexdigest()
            conn.execute("""INSERT OR IGNORE INTO regulatory_updates
                (tenant_id, title, source_url, source_type, notification_date, effective_date, affected_categories_json, excerpt, status,
                 review_status, business_impact, verification_note, content_hash, mode, first_seen_at, last_seen_at)
                VALUES (?,?,?, 'press_report', ?, ?, ?, ?, ?, 'PENDING_REVIEW', ?, ?, ?, 'reference', ?, ?)""",
                         (tenant, r["title"], r["source_url"], r["notification_date"], r["effective_date"], jdump(r["categories"]),
                          r["excerpt"], r["status"], r["impact"], r["note"], h, utcnow(), utcnow()))


def attach_demo_catalog(conn, tenant: str, domain: str, company_id: int, now: str) -> int:
    """DEMO ONLY: when a discovered fictional company is confirmed, load its fictional approved label references and
    verified product-page mappings (the demo stand-in for the brand uploading its approved labels). Returns products added."""
    added = 0
    for p in (p for p in PRODUCTS if p["company_domain"] == domain):
        cur = conn.execute("""INSERT OR IGNORE INTO products (tenant_id, company_id, name, brand, sku, gtin, category, packaging_version, created_at)
                              VALUES (?,?,?,?,?,?,?,?,?)""",
                           (tenant, company_id, p["name"], p["brand"], p["sku"], p["gtin"], p["category"], p["pack"], now))
        added += cur.rowcount
        pid = conn.execute("SELECT id FROM products WHERE tenant_id=? AND company_id=? AND sku=?", (tenant, company_id, p["sku"])).fetchone()["id"]
        conn.execute("""INSERT OR IGNORE INTO product_sources (tenant_id, product_id, url, verified_mapping, packaging_version, created_at)
                        VALUES (?,?,?,1,?,?)""", (tenant, pid, p["url"], p["pack"], now))
        conn.execute("""INSERT OR IGNORE INTO approved_label_versions
            (tenant_id, product_id, version, net_quantity_value, net_quantity_unit, net_quantity_count, ingredients_text,
             approved_claims_json, packaging_version, is_current, approved_by, created_at)
            VALUES (?,?,1,?,?,1,?,?,?,1,'demo-seed (FICTIONAL)',?)""",
                     (tenant, pid, p["qty_value"], p["qty_unit"], p["ingredients"], jdump(p["approved_claims"]), p["pack"], now))
    return added


def seed_demo(conn, tenant: str) -> None:
    """Seed every fictional company + catalog at once. Used by the test suite; the running app instead onboards
    companies one at a time through Crustdata discovery -> confirm (see routes/catalog.confirm_company)."""
    now = utcnow()
    with tx(conn):
        for c in COMPANIES:
            conn.execute("""INSERT OR IGNORE INTO companies (tenant_id, name, domain, industry, description, employee_count, headquarters,
                               crustdata_company_id, match_basis, data_source, confirmed, enriched_at, raw_json, created_at)
                            VALUES (?,?,?,?,?,?,?,?, 'demo_fixture', 'demo', 1, ?, ?, ?)""",
                         (tenant, c["name"], c["domain"], c["industry"], c["description"], c["employee_count"], c["headquarters"],
                          c["id"], now, jdump(c), now))
            cid = conn.execute("SELECT id FROM companies WHERE tenant_id=? AND domain=?", (tenant, c["domain"])).fetchone()["id"]
            attach_demo_catalog(conn, tenant, c["domain"], cid, now)
        set_demo_state(conn, "baseline")


def reset_demo(conn, tenant: str) -> None:
    """Remove every demo company (cascades to its products, evidence, findings and alerts) so the full pipeline —
    starting from Crustdata discovery — can be replayed. Live companies are untouched."""
    with tx(conn):
        conn.execute("DELETE FROM notification_outbox WHERE tenant_id=? AND (payload_json LIKE '%\"data_mode\": \"demo\"%' OR event_type='regulatory_review')", (tenant,))
        conn.execute("DELETE FROM findings WHERE tenant_id=? AND product_id IN "
                     "(SELECT p.id FROM products p JOIN companies c ON c.id=p.company_id WHERE c.data_source='demo')", (tenant,))
        conn.execute("DELETE FROM companies WHERE tenant_id=? AND data_source='demo'", (tenant,))
        conn.execute("DELETE FROM monitoring_runs WHERE tenant_id=? AND mode='demo'", (tenant,))
        conn.execute("DELETE FROM regulatory_updates WHERE tenant_id=? AND mode='demo'", (tenant,))
        conn.execute("DELETE FROM n8n_executions WHERE tenant_id=?", (tenant,))
        set_demo_state(conn, "baseline")


def bootstrap(conn=None, tenant: str | None = None, with_demo: bool | None = None) -> None:
    s = get_settings()
    conn = conn or connect()
    init_db(conn)
    tenant = tenant or s.default_tenant
    seed_rules(conn)
    seed_reference_regs(conn, tenant)
    if with_demo:                 # tests only; the app starts empty and onboards via discovery
        seed_demo(conn, tenant)


if __name__ == "__main__":
    c = connect()
    init_db(c)
    if "--reset-demo" in sys.argv:
        reset_demo(c, get_settings().default_tenant)
    bootstrap(c)
    print(f"database ready at {get_settings().database_path} (mode={get_settings().mode})")
