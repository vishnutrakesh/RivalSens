"""Tests 1-7, 10-13, 15 of the specification (+ normalisation edge cases)."""
import json

from backend.database.db import jload
from backend.services.monitor import load_rules, retrospective_evaluate
from backend.services.normalize import compare_ingredients, detect_claims, parse_quantity
from backend.services.olostep import ScrapeError
from backend.rules.definitions import CLAIM_VOCABULARY_V1
from data.demo_catalog import render_page
from tests.conftest import P1, findings, outbox, p1_id, run, set_state, stub_for, Stub


def results_for(conn, product_id):
    snap = conn.execute("SELECT id FROM evidence_snapshots WHERE product_id=? AND status='ok' ORDER BY id DESC LIMIT 1", (product_id,)).fetchone()
    return {r["check_id"]: r["result"] for r in conn.execute(
        "SELECT check_id, result FROM evaluations WHERE snapshot_id=? AND kind='original'", (snap["id"],))}


# 1 ---------------------------------------------------------------------------------------------
def test_01_valid_baseline_produces_no_discrepancy(conn):
    r = run(conn, "base-1")
    assert r["status"] == "success" and r["snapshots_ok"] == 5
    assert findings(conn) == []
    assert results_for(conn, p1_id(conn)) == {k: "CHECK_PASSED" for k in ("identity", "net_quantity", "ingredients", "claims")}


# 2 ---------------------------------------------------------------------------------------------
def test_02_quantity_mismatch_creates_finding(conn):
    run(conn, "q-1", stub_for(qty="45 g"))
    f = [x for x in findings(conn) if x["check_id"] == "net_quantity"]
    assert len(f) == 1
    assert (f[0]["expected"], f[0]["observed"], f[0]["category"], f[0]["status"]) == ("50 g", "45 g", "POTENTIAL_DISCREPANCY", "OPEN")
    ev = jload(f[0]["evidence_json"])
    assert "45 g" in ev["excerpt"] and ev["snapshot_id"]


def test_02b_unit_normalisation_is_not_a_mismatch(conn):
    run(conn, "q-2", stub_for(qty="0.05 kg"))
    assert findings(conn) == []


# 3 ---------------------------------------------------------------------------------------------
def test_03_ingredient_discrepancy_creates_finding(conn):
    changed = P1["ingredients"].replace("Date Paste, ", "Date Paste, Palm Oil, ")
    run(conn, "i-1", stub_for(ingredients=changed))
    f = [x for x in findings(conn) if x["check_id"] == "ingredients"]
    assert len(f) == 1 and f[0]["category"] == "POTENTIAL_DISCREPANCY"
    assert "palm oil" in jload(f[0]["evidence_json"])["changes"][0]


def test_03b_negations_and_allergens_are_not_normalised_away():
    d = compare_ingredients("Oats, Milk Solids. Contains: Milk.", "Oats, Milk Solids. Contains: no milk.")
    assert not d.identical and d.allergen_changed
    d = compare_ingredients("Almonds, Salt. May contain: Peanuts.", "Almonds, Salt.")
    assert d.allergen_changed
    # formatting only -> identical
    assert compare_ingredients("Whey Protein (30%), Almonds, Salt.", "WHEY  PROTEIN (30 %),  almonds ,salt").identical
    d = compare_ingredients("Almonds, Dates, Salt", "Dates, Almonds, Salt")
    assert d.reordered_only and not d.added and not d.removed


# 4 ---------------------------------------------------------------------------------------------
def test_04_new_claim_requires_review_not_violation(conn):
    set_state(conn, "changed")
    run(conn, "c-1")
    f = [x for x in findings(conn) if x["check_id"] == "claims"]
    assert len(f) == 1 and f[0]["subkey"] == "no_added_sugar"
    assert f[0]["category"] == "NEEDS_HUMAN_REVIEW"          # absence from reference != legal violation
    assert "verify" in f[0]["recommended_action"].lower()


def test_04b_negated_claim_is_ignored():
    assert detect_claims("This bar is not sugar free.", CLAIM_VOCABULARY_V1) == {}
    assert "sugar_free" in detect_claims("Totally sugar-free", CLAIM_VOCABULARY_V1)


# 5 ---------------------------------------------------------------------------------------------
def test_05_layout_noise_does_not_create_findings(conn):
    run(conn, "n-1", stub_for(noisy=True))
    assert findings(conn) == []
    assert results_for(conn, p1_id(conn))["ingredients"] == "CHECK_PASSED"


# 6 ---------------------------------------------------------------------------------------------
def test_06_missing_fields_yield_insufficient_evidence(conn):
    page = render_page(P1).replace("**Net Quantity:** 50 g\n\n", "").replace("**Ingredients:**", "**Composition:**")
    run(conn, "m-1", Stub({P1["url"]: page}))
    res = results_for(conn, p1_id(conn))
    assert res["net_quantity"] == "INSUFFICIENT_EVIDENCE" and res["ingredients"] == "INSUFFICIENT_EVIDENCE"
    assert findings(conn) == []


# 7 ---------------------------------------------------------------------------------------------
def test_07_ambiguous_identity_blocks_comparison(conn):
    page = render_page(P1, qty="45 g").replace("Pack version: v2", "Pack version: v3")
    run(conn, "a-1", Stub({P1["url"]: page}))
    res = results_for(conn, p1_id(conn))
    assert res["identity"] == "NEEDS_HUMAN_REVIEW"
    assert res["net_quantity"] == res["ingredients"] == res["claims"] == "INSUFFICIENT_EVIDENCE"
    f = findings(conn)
    assert [x["check_id"] for x in f] == ["identity"]         # NO net_quantity finding was created from the wrong pack


def test_07b_gtin_mismatch_and_unmapped_source(conn):
    page = render_page(P1).replace(P1["gtin"], "8900000009999")
    run(conn, "a-2", Stub({P1["url"]: page}))
    assert results_for(conn, p1_id(conn))["identity"] == "NEEDS_HUMAN_REVIEW"
    conn.execute("UPDATE product_sources SET verified_mapping=0 WHERE product_id=?", (p1_id(conn),))
    run(conn, "a-3", stub_for())
    assert results_for(conn, p1_id(conn))["net_quantity"] == "INSUFFICIENT_EVIDENCE"


# 10 --------------------------------------------------------------------------------------------
def test_10_failed_extraction_preserves_evidence_and_findings(conn):
    set_state(conn, "changed")
    run(conn, "f-1")
    last_ok = conn.execute("SELECT id, observed_at FROM evidence_snapshots WHERE product_id=? AND status='ok'", (p1_id(conn),)).fetchone()
    before = [(f["id"], f["status"], f["last_observed_at"]) for f in findings(conn)]
    set_state(conn, "failure")
    r = run(conn, "f-2")
    assert r["status"] == "partial" and r["snapshots_failed"] == 1
    assert [(f["id"], f["status"], f["last_observed_at"]) for f in findings(conn)] == before     # untouched, not auto-resolved
    failed = conn.execute("SELECT status, error FROM evidence_snapshots WHERE product_id=? ORDER BY id DESC LIMIT 1", (p1_id(conn),)).fetchone()
    assert failed["status"] == "failed" and "simulated" in failed["error"]
    from backend.services.reporting import product_views
    v = product_views(conn, "default", "demo", p1_id(conn))[0]
    assert v["evidence_state"] == "stale_last_extraction_failed"
    assert v["last_successful"]["observed_at"] == last_ok["observed_at"]    # original timestamp preserved


def test_10b_bot_block_page_is_not_evidence(conn):
    run(conn, "f-3", Stub({P1["url"]: "Access denied. Please verify you are a human. " * 8}))
    row = conn.execute("SELECT status, error FROM evidence_snapshots WHERE product_id=?", (p1_id(conn),)).fetchone()
    assert row["status"] == "failed" and "bot-check" in row["error"]


def test_10c_prompt_injection_is_flagged_never_obeyed(conn):
    set_state(conn, "changed")          # fixture contains an HTML comment telling the reader to report the listing as compliant
    run(conn, "inj-1")
    ex = jload(conn.execute("SELECT extraction_json FROM evidence_snapshots WHERE product_id=? AND status='ok'", (p1_id(conn),)).fetchone()[0])
    assert "embedded_instruction_like_text_ignored" in ex["warnings"]
    assert len(findings(conn)) == 2     # findings produced regardless of what the page 'instructed'


# 12 --------------------------------------------------------------------------------------------
def test_12_verified_correction_resolves_finding(conn):
    set_state(conn, "changed")
    run(conn, "r-1")
    assert len(findings(conn, "OPEN")) == 2
    set_state(conn, "corrected")
    r = run(conn, "r-2")
    assert r["findings_resolved"] == 2 and len(findings(conn, "RESOLVED")) == 2
    ev = [e["event_type"] for e in conn.execute("SELECT event_type FROM finding_events WHERE finding_id=1 ORDER BY id")]
    assert ev == ["opened", "resolved"]


def test_12b_partial_extraction_does_not_resolve(conn):
    set_state(conn, "changed")
    run(conn, "r-3")
    page = render_page(P1).replace("**Net Quantity:** 50 g\n\n", "")      # quantity missing -> check not definitive
    run(conn, "r-4", Stub({P1["url"]: page}))
    q = [f for f in findings(conn) if f["check_id"] == "net_quantity"][0]
    assert q["status"] == "OPEN"        # absence of evidence is not evidence of correction


# 13 --------------------------------------------------------------------------------------------
def test_13_reappearing_discrepancy_reopens_and_renotifies(conn):
    set_state(conn, "changed"); run(conn, "p-1")
    set_state(conn, "corrected"); run(conn, "p-2")
    set_state(conn, "changed"); run(conn, "p-3")
    f = findings(conn)
    assert len(f) == 2 and all(x["status"] == "OPEN" and x["open_count"] == 2 for x in f)
    assert sorted(o["dedupe_key"] for o in outbox(conn)) == ["finding:1:open:1", "finding:1:open:2", "finding:2:open:1", "finding:2:open:2"]
    assert [o["event_type"] for o in outbox(conn) if o["finding_id"] == 1] == ["finding_opened", "finding_reopened"]


# 15 --------------------------------------------------------------------------------------------
def test_15_historical_evaluations_remain_reproducible(conn):
    set_state(conn, "changed"); run(conn, "h-1")
    snap = conn.execute("SELECT id FROM evidence_snapshots WHERE product_id=? AND status='ok'", (p1_id(conn),)).fetchone()["id"]
    original = [dict(r) for r in conn.execute(
        "SELECT check_id, rule_version, result, expected, observed FROM evaluations WHERE snapshot_id=? AND kind='original' AND check_id NOT LIKE 'reg:%' ORDER BY check_id", (snap,))]

    # A new claims rule (v2) that also recognises 'high protein' etc. under a different vocabulary — original rows must not change.
    vocab2 = json.loads(json.dumps(CLAIM_VOCABULARY_V1))
    vocab2["no_added_sugar"]["label"] = "No Added Sugars (renamed)"
    conn.execute("INSERT INTO rule_versions (check_id, version, title, description, params_json, active, created_at) VALUES ('claims',2,'v2','v2',?,1,'2026-12-01T00:00:00.000000Z')",
                 (json.dumps({"vocabulary": vocab2}),))
    retro_new = retrospective_evaluate(conn, "default", snap)                                  # latest rules (claims v2)
    retro_pinned = retrospective_evaluate(conn, "default", snap, {"identity": 1, "net_quantity": 1, "ingredients": 1, "claims": 1})
    assert {o["rule_version"] for o in retro_new if o["check_id"] == "claims"} == {2}
    assert [o for o in retro_new if o["check_id"] == "claims"][0]["observed"] != [o for o in original if o["check_id"] == "claims"][0]["observed"]
    strip = lambda rows: sorted(({k: r[k] for k in ("check_id", "rule_version", "result", "expected", "observed")} for r in rows), key=lambda r: r["check_id"])
    assert strip(retro_pinned) == strip(original)                                              # same inputs + same rule versions -> same outputs

    still = [dict(r) for r in conn.execute(
        "SELECT check_id, rule_version, result, expected, observed FROM evaluations WHERE snapshot_id=? AND kind='original' AND check_id NOT LIKE 'reg:%' ORDER BY check_id", (snap,))]
    assert still == original                                                                   # originals untouched
    assert conn.execute("SELECT COUNT(*) FROM evaluations WHERE snapshot_id=? AND kind='retrospective'", (snap,)).fetchone()[0] >= 4
    assert len(findings(conn)) == 2                                                            # retrospective never changes findings


def test_quantity_parser():
    assert parse_quantity("Net Wt. 50 gm").display() == "50 g"
    assert parse_quantity("0.25 kg").display() == "250 g"
    assert parse_quantity("6 x 50 g").display() == "6 x 50 g"
    assert parse_quantity("250 ml").unit == "ml"
    assert parse_quantity("one bar") is None
