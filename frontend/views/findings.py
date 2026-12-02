import streamlit as st

from frontend.components import api, ui
from frontend.components.ui import esc

ui.page_header("Findings", "Potential discrepancies for a person to review. Each one links to the exact source evidence.")
prods = (api.safe(api.get, "/products") or {"products": []})["products"]
comps = (api.safe(api.get, "/companies") or {"companies": []})["companies"]

f1, f2, f3, f4 = st.columns(4)
company = f1.selectbox("Company", [None] + comps, format_func=lambda c: "All companies" if c is None else c["name"])
product = f2.selectbox("Product", [None] + prods, format_func=lambda p: "All products" if p is None else p["name"])
severity = f3.selectbox("Severity", [None, "high", "medium", "low"], format_func=lambda s: "Any severity" if s is None else s.title())
status = f4.selectbox("Review status", [None, "OPEN", "UNDER_REVIEW", "RESOLVED"],
                      format_func=lambda s: "Any status" if s is None else s.replace("_", " ").capitalize())

data = api.safe(api.get, "/findings", company_id=company["id"] if company else None, product_id=product["id"] if product else None,
                severity=severity, status=status)
if not data:
    st.stop()
fs = data["findings"]
if not fs:
    ui.card('<h4>No findings</h4><div class="cw-muted">Nothing matches these filters. Findings appear after a monitoring run detects a difference from an approved reference.</div>')

for f in fs:
    with st.expander(f"{f['ref']} · {f['product']} — {f['summary']}", expanded=(f["status"] != "RESOLVED" and len(fs) <= 3)):
        d = api.safe(api.get, f"/findings/{f['id']}")
        if not d:
            continue
        ui.md(badge_row := f'{ui.badge(d["status"])} {ui.badge(d["category"])} {ui.badge(d["severity"], d["severity"].title() + " priority")}')
        ui.md(ui.compare(d["expected"], d["observed"]))
        ui.md("<div style='height:.9rem'></div>")
        ui.md(ui.kv([("Company", esc(d["company"])), ("Check", esc(f"{d['rule_ref'].replace('_', ' ')} (rule v{d['rule_version']})")),
                     ("Source", esc(d["source_url"])), ("Observed", esc(ui.fmt_time(d["observed_at"]))),
                     ("First detected", esc(ui.fmt_time(d["first_detected_at"]))), ("Last observed", esc(ui.fmt_time(d["last_observed_at"]))),
                     ("Next step", esc(d["recommended_action"]))]))
        ev = d["evidence"]
        ui.md(f"<div class='cw-muted' style='margin:1rem 0 .3rem'>Source evidence (snapshot {esc(ev.get('snapshot_id'))})</div>"
              f"<div class='cw-evidence'>{esc(ev.get('excerpt') or ev.get('reasons') or '')}</div>")
        if ev.get("changes"):
            ui.md("<div class='cw-muted' style='margin:.8rem 0 .3rem'>What changed</div>" + "".join(f"<div>• {esc(c)}</div>" for c in ev["changes"]))
        tl = st.tabs(["Timeline", "Related observations"])
        with tl[0]:
            ui.md(ui.table(["When", "Event", "By", "Note"], [[esc(ui.fmt_time(e["at"])), esc(e["event_type"]), esc(e["actor"]), esc(e["note"] or "")] for e in reversed(d["events"])]))
        with tl[1]:
            ui.md(ui.table(["Observed", "Result", "Expected", "Observed value"], [[esc(ui.fmt_time(h["observed_at"])), ui.badge(h["result"]), esc(h["expected"]), esc(h["observed"])] for h in d["history"]]))
        note = st.text_input("Note (optional)", key=f"n{f['id']}")
        b = st.columns(4)
        if d["status"] == "OPEN" and b[0].button("Acknowledge", key=f"a{f['id']}"):
            if api.safe(api.patch, f"/findings/{f['id']}", {"action": "acknowledge", "note": note or None}):
                st.rerun()
        if d["status"] != "RESOLVED" and b[1].button("Mark resolved", key=f"r{f['id']}", type="primary"):
            if api.safe(api.patch, f"/findings/{f['id']}", {"action": "resolve", "note": note or None}):
                st.rerun()
        if d["status"] == "RESOLVED" and b[2].button("Reopen", key=f"o{f['id']}"):
            if api.safe(api.patch, f"/findings/{f['id']}", {"action": "reopen", "note": note or None}):
                st.rerun()
