import uuid

import streamlit as st

from frontend.components import api, ui
from frontend.components.ui import esc

ui.page_header("Products", "What each listing says now, what you approved, and every observation in between.")
data = api.safe(api.get, "/products")
if not data:
    st.stop()
products = data["products"]
if not products:
    st.info("No products yet. Confirm a company and add a product page first.")
    st.stop()

ui.card(ui.table(["Product", "Company", "Evidence", "Last checked", "Open results"],
                 [[f"<b>{esc(p['name'])}</b><div class='cw-muted'>{esc(p['sku'])}</div>", esc(p["company_name"]), ui.badge(p["evidence_state"]),
                   esc(ui.fmt_time((p["latest_attempt"] or {}).get("observed_at"))),
                   " ".join(ui.badge(v["result"]) for k, v in p["latest_results"].items() if v["result"] not in ("CHECK_PASSED",) and not k.startswith("reg:")) or ui.badge("CHECK_PASSED")]
                  for p in products]))

sel = st.selectbox("Inspect product", products, format_func=lambda p: f"{p['name']} — {p['company_name']}")
p = sel
if st.button("Check this product now", type="primary"):
    r = api.safe(api.post, "/monitor/run", {"run_key": f"manual-{uuid.uuid4().hex[:10]}", "product_ids": [p["id"]], "trigger": "manual"})
    if r:
        st.toast(f"Run {r['status']}")
        st.rerun()

lo, la = p["last_successful"], p["latest_attempt"]
if p["evidence_state"].startswith("stale") and lo:
    ui.md(f'<div class="cw-banner demo"><b>Showing older evidence.</b> The latest extraction failed ({esc(ui.fmt_time(la["observed_at"]))}): '
          f'{esc(la["error"])}. The values below were observed {esc(ui.fmt_time(lo["observed_at"]))} and may be out of date.</div>')

src = p["sources"][0] if p["sources"] else None
lab = p["approved_label"]
ex = lo["extraction"] if lo else {}
tabs = st.tabs(["Latest vs approved", "Snapshot history"])
with tabs[0]:
    if src:
        ui.md(f'<div class="cw-muted" style="margin-bottom:.8rem">Monitoring source: {esc(src["url"])} · mapping {"verified by a person" if src["verified_mapping"] else "<b>not verified</b>"}</div>')
    res = p["latest_results"]
    rows = []
    if lab:
        q = f"{lab['net_quantity_value']} {lab['net_quantity_unit']}"
        rows = [["Net quantity", esc(q), esc(ex.get("net_quantity_text") or "—"), ui.badge(res.get("net_quantity", {}).get("result"))],
                ["Ingredients", esc(lab["ingredients_text"]), esc(ex.get("ingredients_text") or "—"), ui.badge(res.get("ingredients", {}).get("result"))],
                ["Marketing claims", esc(", ".join(lab["approved_claims"]) or "none approved"), esc(res.get("claims", {}).get("observed") or "—"), ui.badge(res.get("claims", {}).get("result"))],
                ["Product identity", esc(f"pack {lab['packaging_version'] or '—'}, GTIN {p['gtin'] or '—'}"), esc(f"pack {ex.get('pack_version') or '—'}, GTIN {ex.get('gtin') or '—'}"), ui.badge(res.get("identity", {}).get("result"))]]
    ui.card(ui.table(["Attribute", "Approved reference", "Latest observed", "Result"], rows, "No evaluation yet. Run monitoring."))
    if lo:
        q = lo["quality"]
        warn = ex.get("warnings") or []
        ui.md(ui.kv([("Extraction", ui.badge("ok") + f' <span class="cw-muted">completeness {int(q.get("completeness", 0) * 100)}% · {esc(", ".join(q.get("fields_missing") or [])) or "no missing fields"}</span>'),
                     ("FSSAI licence on page", esc(ex.get("fssai_license") or "not found")), ("Observed", esc(ui.fmt_time(lo["observed_at"])) + f' · {esc(lo["mode"])} data'),
                     ("Page warnings", ui.badge("NEEDS_HUMAN_REVIEW", "Instruction-like text found and ignored") if warn else "none")]))
with tabs[1]:
    hist = api.safe(api.get, f"/products/{p['id']}/history")
    if hist:
        rows = []
        for s in hist["snapshots"]:
            ev = [e for e in s["evaluations"] if e["kind"] == "original" and not e["check_id"].startswith("reg:") and e["check_id"] != "identity"]
            rows.append([esc(ui.fmt_time(s["observed_at"])), ui.badge(s["status"]), esc(s["mode"]),
                         " ".join(ui.badge(e["result"], f"{e['check_id'].replace('_', ' ')}") for e in ev if e["result"] != "CHECK_PASSED") or (ui.badge("CHECK_PASSED") if s["status"] == "ok" else esc(s["error"] or "")),
                         f"<span class='cw-muted'>{esc((s['content_hash'] or '')[:10])}</span>"])
        ui.card(ui.table(["Observed", "Extraction", "Data", "Needs attention", "Content hash"], rows, "No snapshots yet."))
