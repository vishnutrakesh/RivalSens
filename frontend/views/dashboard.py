import uuid

import streamlit as st

from frontend.components import api, ui
from frontend.components.ui import esc

stats = api.safe(api.get, "/dashboard/stats")
if not stats:
    st.stop()
mode = stats["mode"]

ui.md('<div class="cw-hero"><h1>Compliance, continuously verified.</h1>'
      '<p>RivalSens checks your product listings against your approved references, keeps the evidence, '
      'and tells you the moment something drifts.</p></div>')
ui.mode_banner(mode)

h = stats["monitoring_health"]
last = stats["last_successful_run"]
ui.stats_grid([
    (stats["companies_monitored"], "Companies monitored"), (stats["products_monitored"], "Products monitored"),
    (stats["open_findings"], "Open review findings"), (stats["resolved_findings"], "Resolved findings"),
    (stats["upcoming_regulatory"], "Upcoming regulatory items"), (stats["pending_notifications"], "Notifications waiting"),
])

c1, c2 = st.columns(2)
with c1:
    ui.card("<h4>Monitoring health</h4>" + ui.kv([
        ("State", ui.badge(h["state"])),
        ("Recent runs", esc(f"{h['success']} success · {h['partial']} partial · {h['failed']} failed (last {h['runs_considered']})") if h["runs_considered"] else "No runs recorded yet"),
        ("Last successful run", esc(ui.fmt_time(last["finished_at"])) + (f' <span class="cw-muted">({esc(last["run_key"])})</span>' if last else "") if last else "—"),
    ]))
with c2:
    items = "".join(f'<div class="cw-item"><b>{esc(a["title"])}</b><div class="cw-muted">{esc(a["detail"])} · {esc(ui.fmt_time(a["at"]))}</div></div>'
                    for a in stats["recent_activity"]) or '<div class="cw-muted">Activity appears here after the first monitoring run.</div>'
    ui.card(f"<h4>Recent activity</h4>{items}")

if mode == "demo":
    demo = api.safe(api.get, "/demo/state") or {}
    state = demo.get("state", "baseline")
    ui.md("<h3 style='margin-top:1.6rem'>Demo controls</h3>")
    desc = demo.get("descriptions", {})
    ui.card("<h4>Scenario</h4>" + ui.kv([("Listing currently serves", f"<b>{esc(state)}</b> — {esc(desc.get(state, ''))}")]) +
            "<p class='cw-muted' style='margin:.8rem 0 0'>Advance the fictional product page, then run monitoring. "
            "Run order for the story: baseline → changed → run again (no duplicates) → failure → corrected.</p>")
    b = st.columns(5)
    if b[0].button("Advance scenario", type="primary", use_container_width=True):
        r = api.safe(api.post, "/demo/advance")
        if r:
            st.toast(f"Listing is now: {r['state']}")
            st.rerun()
    if b[1].button("Run monitoring", use_container_width=True):
        r = api.safe(api.post, "/monitor/run", {"run_key": f"demo-{uuid.uuid4().hex[:8]}", "trigger": "demo"})
        if r:
            st.toast(f"Run {r['status']}: {r['findings_opened']} opened, {r['findings_resolved']} resolved, {r['snapshots_failed']} failed")
            st.rerun()
    if b[2].button("Repeat last request", use_container_width=True, help="Sends the same run key twice to show deduplication"):
        key = f"dup-{uuid.uuid4().hex[:6]}"
        r1 = api.safe(api.post, "/monitor/run", {"run_key": key, "trigger": "demo"})
        r2 = api.safe(api.post, "/monitor/run", {"run_key": key, "trigger": "demo"})
        if r1 and r2:
            st.toast(f"Second request ignored: duplicate={r2['duplicate']}")
            st.rerun()
    if b[3].button("Deliver notifications", use_container_width=True, help="Demo stand-in for the n8n delivery workflow"):
        r = api.safe(api.post, "/notifications/deliver-local")
        if r:
            st.toast(f"Delivered {r['sent']} (demo console, not n8n)")
            st.rerun()
    if b[4].button("Reset demo", use_container_width=True):
        if api.safe(api.post, "/demo/reset"):
            st.rerun()
