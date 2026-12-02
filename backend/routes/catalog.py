"""Companies and products."""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException

from backend.config import Settings
from backend.database.db import jdump, one, rows, tx, utcnow
from backend.deps import get_conn, require_auth, settings_dep, tenant
from backend.models.schemas import CompanyIn, DiscoverRequest, ProductIn
from backend.services.crustdata import CrustdataError, get_company_client
from backend.services.http_utils import UnsafeURL, validate_source_url
from backend.services.normalize import parse_quantity
from backend.services.reporting import mc, product_views

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/companies", tags=["companies"])
def list_companies(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    return {"mode": s.mode, "companies": rows(conn.execute(
        f"""SELECT c.*, (SELECT COUNT(*) FROM products p WHERE p.company_id=c.id) AS product_count FROM companies c
            WHERE c.tenant_id=? AND {mc(s.mode)} ORDER BY c.name""", (t,)))}


@router.post("/companies/discover", tags=["companies"])
def discover(body: DiscoverRequest, conn=Depends(get_conn), s: Settings = Depends(settings_dep)):
    """Crustdata company discovery. LIVE MODE errors are surfaced as-is — demo data is never substituted."""
    client = get_company_client(s, conn)
    try:
        found = client.discover(body.query, body.limit, body.country)
    except CrustdataError as exc:
        raise HTTPException(502, f"Crustdata request failed: {exc}")
    return {"mode": s.mode, "source": "crustdata" if s.mode == "live" else "demo_fixture (FICTIONAL)",
            "note": "Company identification is a lead only — not proof of product ownership, FSSAI licensing or compliance.",
            "results": [{**{k: v for k, v in c.__dict__.items() if k != "raw"}} for c in found]}


@router.post("/companies", status_code=201, tags=["companies"])
def confirm_company(body: CompanyIn, conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    """Human confirmation that this domain is the company to monitor. Enrichment failure never blocks onboarding."""
    prof = {"industry": body.industry, "description": body.description, "employee_count": body.employee_count,
            "headquarters": body.headquarters, "crustdata_company_id": body.crustdata_company_id,
            "match_basis": body.match_basis, "crustdata_confidence": body.crustdata_confidence}
    warning = None
    if body.enrich:
        try:
            enriched = get_company_client(s, conn).enrich_by_domain(body.domain)
            if enriched:
                for k in ("industry", "description", "employee_count", "headquarters", "crustdata_company_id"):
                    prof[k] = getattr(enriched, k) or prof[k]
                prof["match_basis"], prof["crustdata_confidence"] = enriched.match_basis, enriched.crustdata_confidence
            else:
                warning = "Crustdata returned no record for this domain; stored as entered."
        except CrustdataError as exc:
            warning = f"Enrichment failed ({exc}); company stored without enrichment. Monitoring is unaffected."
    source = "demo" if s.demo_mode else ("live" if prof["crustdata_company_id"] else "manual")
    now = utcnow()
    with tx(conn):
        conn.execute("""INSERT INTO companies (tenant_id, name, domain, industry, description, employee_count, headquarters,
                          crustdata_company_id, match_basis, crustdata_confidence, data_source, confirmed, enriched_at, raw_json, created_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?,?,?)
                        ON CONFLICT(tenant_id, domain) DO UPDATE SET confirmed=1, name=excluded.name""",
                     (t, body.name, body.domain, prof["industry"], prof["description"], prof["employee_count"], prof["headquarters"],
                      prof["crustdata_company_id"], prof["match_basis"], prof["crustdata_confidence"], source,
                      now if prof["crustdata_company_id"] else None, jdump(prof), now))
        company = one(conn.execute("SELECT * FROM companies WHERE tenant_id=? AND domain=?", (t, body.domain)))
        loaded = 0
        if s.demo_mode:
            from data.seed import attach_demo_catalog
            loaded = attach_demo_catalog(conn, t, body.domain, company["id"], now)
    note = (f"Demo: loaded {loaded} fictional approved product reference(s) for monitoring." if s.demo_mode else
            "Add products with their approved label and page URL to start monitoring.")
    return {"company": company, "products_added": loaded, "note": note, "warning": warning}


@router.get("/products", tags=["products"])
def list_products(conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    return {"mode": s.mode, "products": product_views(conn, t, s.mode)}


@router.post("/products", status_code=201, tags=["products"])
def add_product(body: ProductIn, conn=Depends(get_conn), t: str = Depends(tenant), s: Settings = Depends(settings_dep)):
    company = one(conn.execute("SELECT * FROM companies WHERE id=? AND tenant_id=? AND confirmed=1", (body.company_id, t)))
    if not company:
        raise HTTPException(404, "confirmed company not found")
    try:
        url = validate_source_url(body.source_url, company_domain=company["domain"], demo_mode=s.demo_mode, resolve=not s.demo_mode)
    except UnsafeURL as exc:
        raise HTTPException(422, f"source URL rejected: {exc}")
    qty = parse_quantity(body.approved_label.net_quantity)
    if not qty:
        raise HTTPException(422, "approved net quantity could not be parsed (use e.g. '50 g' or '250 ml')")
    now = utcnow()
    try:
        with tx(conn):
            cur = conn.execute("""INSERT INTO products (tenant_id, company_id, name, brand, sku, gtin, category, packaging_version, created_at)
                                  VALUES (?,?,?,?,?,?,?,?,?)""",
                               (t, body.company_id, body.name, body.brand, body.sku, body.gtin, body.category, body.packaging_version, now))
            pid = cur.lastrowid
            conn.execute("INSERT INTO product_sources (tenant_id, product_id, url, verified_mapping, packaging_version, created_at) VALUES (?,?,?,?,?,?)",
                         (t, pid, url, int(body.verified_mapping), body.packaging_version, now))
            conn.execute("""INSERT INTO approved_label_versions (tenant_id, product_id, version, net_quantity_value, net_quantity_unit,
                              net_quantity_count, ingredients_text, approved_claims_json, packaging_version, is_current, approved_by, created_at)
                            VALUES (?,?,1,?,?,?,?,?,?,1,'user',?)""",
                         (t, pid, format(qty.value.normalize(), "f"), qty.unit, qty.count, body.approved_label.ingredients,
                          jdump(body.approved_label.approved_claims), body.approved_label.packaging_version or body.packaging_version, now))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "a product with this SKU already exists for this company")
    return product_views(conn, t, "demo" if company["data_source"] == "demo" else "live", pid)[0]


@router.get("/products/{product_id}/history", tags=["products"])
def product_history(product_id: int, conn=Depends(get_conn), t: str = Depends(tenant)):
    p = one(conn.execute("SELECT id, name FROM products WHERE id=? AND tenant_id=?", (product_id, t)))
    if not p:
        raise HTTPException(404, "product not found")
    snaps = rows(conn.execute("""SELECT id, observed_at, status, mode, url, completeness, content_hash, error, run_id
                                 FROM evidence_snapshots WHERE product_id=? ORDER BY id DESC LIMIT 100""", (product_id,)))
    for sn in snaps:
        sn["evaluations"] = rows(conn.execute("SELECT check_id, result, expected, observed, rule_version, engine_version, kind FROM evaluations WHERE snapshot_id=? ORDER BY check_id, kind", (sn["id"],)))
    last_ok = next((x for x in snaps if x["status"] == "ok"), None)
    return {"product": p, "snapshots": snaps, "last_successful_observed_at": last_ok["observed_at"] if last_ok else None,
            "latest_attempt_failed": bool(snaps and snaps[0]["status"] == "failed")}


@router.get("/snapshots/{snapshot_id}", tags=["products"])
def snapshot_detail(snapshot_id: int, conn=Depends(get_conn), t: str = Depends(tenant)):
    from backend.database.db import jload
    sn = one(conn.execute("SELECT * FROM evidence_snapshots WHERE id=? AND tenant_id=?", (snapshot_id, t)))
    if not sn:
        raise HTTPException(404, "snapshot not found")
    sn["extraction"] = jload(sn.pop("extraction_json"), {})
    sn["quality"] = jload(sn.pop("quality_json"), {})
    return sn
