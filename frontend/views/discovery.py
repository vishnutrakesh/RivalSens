import streamlit as st

from frontend.components import api, ui
from frontend.components.ui import esc

ui.page_header("Companies", "Find food brands with Crustdata, confirm the one you mean, then add the product pages to watch.")

q = st.text_input("Search", value="protein bar snack brand India", label_visibility="collapsed", placeholder="Describe the brands you are looking for")
if st.button("Search Crustdata", type="primary"):
    res = api.safe(api.post, "/companies/discover", {"query": q, "limit": 10})
    st.session_state["discover"] = res

res = st.session_state.get("discover")
if res:
    ui.md(f'<div class="cw-muted" style="margin:.6rem 0 1rem">Source: {esc(res["source"])}. {esc(res["note"])}</div>')
    for i, c in enumerate(res["results"]):
        with st.expander(f"{c['name']} — {c['domain'] or 'no domain'}"):
            ui.md(ui.kv([("Website", esc(c["domain"] or "Not provided")), ("Industry", esc(c["industry"] or "Not provided")),
                         ("Description", esc(c["description"] or "Not provided by the API")),
                         ("Employees", esc(c["employee_count"] if c["employee_count"] is not None else "Not provided")),
                         ("Headquarters", esc(c["headquarters"] or "Not provided")),
                         ("Match basis", esc(c["match_basis"])),
                         ("Crustdata confidence", esc(c["crustdata_confidence"] or "Not provided by the API")),
                         ("Data", ui.badge("stale_last_extraction_failed" if c["data_source"] == "demo" else "current",
                                           "Fictional demo data" if c["data_source"] == "demo" else "Live Crustdata" + (" (cached)" if c["cached"] else "")))]))
            if c["domain"] and st.button("Confirm this company", key=f"conf{i}"):
                r = api.safe(api.post, "/companies", {k: c[k] for k in ("name", "domain", "industry", "description", "employee_count", "headquarters",
                                                                       "crustdata_company_id", "match_basis", "crustdata_confidence")} | {"enrich": False})
                if r:
                    st.session_state["confirm_msg"] = f"Confirmed {r['company']['name']}. {r['note']}" + (f" {r['warning']}" if r.get("warning") else "")
                    st.rerun()

if msg := st.session_state.pop("confirm_msg", None):
    st.success(msg)

ui.md("<h3 style='margin-top:2rem'>Confirmed companies</h3>")
data = api.safe(api.get, "/companies") or {"companies": []}
comps = data["companies"]
ui.card(ui.table(["Company", "Website", "Industry", "Employees", "Products", "Source"],
                 [[f"<b>{esc(c['name'])}</b>", esc(c["domain"]), esc(c["industry"] or "—"), esc(c["employee_count"] or "—"),
                   esc(c["product_count"]), ui.badge("stale_last_extraction_failed" if c["data_source"] == "demo" else "current", c["data_source"].title())]
                  for c in comps if c["confirmed"]], "No confirmed companies yet. Search above and confirm one."))

if comps:
    ui.md("<h3 style='margin-top:2rem'>Add a product to monitor</h3>")
    if data["mode"] == "demo":
        ui.md('<div class="cw-muted" style="margin-bottom:.8rem">In demo mode only the bundled fictional pages can be monitored; the form is shown so you can see what onboarding asks for.</div>')
    with st.form("addproduct"):
        names = {f"{c['name']} ({c['domain']})": c for c in comps if c["confirmed"]}
        sel = st.selectbox("Company", list(names))
        a, b = st.columns(2)
        name, sku = a.text_input("Product name"), b.text_input("SKU")
        url = st.text_input("Product page URL", placeholder="https://yourbrand.com/products/…")
        a, b, c3 = st.columns(3)
        gtin, pack, qty = a.text_input("GTIN (optional)"), b.text_input("Packaging version"), c3.text_input("Approved net quantity", placeholder="50 g")
        ing = st.text_area("Approved ingredient list", height=90)
        claims = st.multiselect("Approved marketing claims", ["high_protein", "no_added_sugar", "sugar_free", "zero_sugar", "gluten_free",
                                                              "hundred_percent_natural", "no_preservatives", "vegan"])
        verified = st.checkbox("I confirm this URL shows exactly this product and pack version")
        if st.form_submit_button("Add product", type="primary"):
            r = api.safe(api.post, "/products", {"company_id": names[sel]["id"], "name": name, "sku": sku, "gtin": gtin or None, "packaging_version": pack or None,
                                                "source_url": url, "verified_mapping": verified,
                                                "approved_label": {"net_quantity": qty, "ingredients": ing, "approved_claims": claims, "packaging_version": pack or None}})
            if r:
                st.success(f"Added {r['name']}.")
