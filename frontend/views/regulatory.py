import streamlit as st

from frontend.components import api, ui
from frontend.components.ui import esc

ui.page_header("Regulatory watchlist", "Developments from FSSAI and the courts that could affect your labels. Nothing here is treated as in force until a person confirms it.")

if st.button("Check sources now", type="primary"):
    r = api.safe(api.post, "/regulations/check")
    if r:
        (st.success if r["ok"] else st.error)(f"{len(r.get('new', []))} new, {len(r.get('changed', []))} changed" if r["ok"] else r["error"])

data = api.safe(api.get, "/regulations")
if not data:
    st.stop()
regs = data["regulations"]
if not regs:
    ui.card('<h4>Nothing tracked yet</h4><div class="cw-muted">Run a source check to scan the regulator’s notifications page.</div>')

for r in regs:
    src_label = {"press_report": "Press report — primary source not yet verified", "official": "Official source", "demo_fixture": "Fictional demo fixture"}[r["source_type"]]
    ui.md(f'<div class="cw-card"><div style="display:flex;gap:.5rem;flex-wrap:wrap;margin-bottom:.6rem">{ui.badge(r["status"])} {ui.badge(r["review_status"])} '
          f'<span class="cw-pill cw-mute">{esc(src_label)}</span></div>'
          f'<h4 style="font-size:1.15rem;line-height:1.3">{esc(r["title"])}</h4>'
          + ui.kv([("Notified", esc(r["notification_date"] or "Not established")), ("Effective", esc(r["effective_date"] or "Not established")),
                   ("Affected categories", esc(", ".join(r["affected_categories"]) or "Not established")),
                   ("Business impact", esc(r["business_impact"] or "—")), ("Source", esc(r["source_url"])),
                   ("Evidence excerpt", esc(r["excerpt"])), ("Verification", esc(r["verification_note"] or "—"))]) + "</div>")
    if r["review_status"] == "PENDING_REVIEW":
        with st.expander(f"Review “{r['title'][:60]}…”"):
            note = st.text_input("What primary source did you check?", key=f"vn{r['id']}", placeholder="e.g. Gazette of India notification, 6 Nov 2026")
            eff = st.text_input("Effective date (YYYY-MM-DD, only if the notification states it)", key=f"ed{r['id']}")
            c = st.columns(3)
            if c[0].button("Mark reviewed", key=f"rv{r['id']}", type="primary"):
                body = {"review_status": "REVIEWED", "verification_note": note or None}
                if eff:
                    body["effective_date"] = eff
                if api.safe(api.patch, f"/regulations/{r['id']}", body):
                    st.rerun()
            if c[1].button("Not relevant", key=f"rj{r['id']}"):
                if api.safe(api.patch, f"/regulations/{r['id']}", {"review_status": "REJECTED"}):
                    st.rerun()
