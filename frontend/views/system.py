import streamlit as st

from frontend.components import api, ui
from frontend.components.ui import esc

ui.page_header("System", "Measured facts about integrations, workflows and delivery. Nothing on this page is estimated.")
h = api.safe(api.get, "/system/health")
if not h:
    st.stop()
runs = (api.safe(api.get, "/monitor/runs", limit=10) or {"runs": []})["runs"]
sv = h["services"]


def svc(name, s, role):
    last = s.get("last_call")
    status = ("Not configured" if not s["configured"] else ("No calls yet" if not last else ("Last call succeeded" if last["ok"] else "Last call failed")))
    kind = "mute" if not s["configured"] or not last else ("ok" if last["ok"] else "bad")
    return (f'<div class="cw-card"><h4>{name}</h4><div class="cw-muted" style="margin-bottom:.6rem">{role}</div>'
            f'<span class="cw-pill cw-{kind}">{status}</span>'
            + (f'<div class="cw-muted" style="margin-top:.6rem">{esc(ui.fmt_time(last["at"]))} · HTTP {esc(last["status_code"])} · success rate {int((s["recent_success_rate"] or 0) * 100)}% of last {s["calls_logged"]}</div>' if last else "") + "</div>")


c = st.columns(3)
c[0].markdown(svc("Olostep", sv["olostep"], "Reads product pages and regulator sources"), unsafe_allow_html=True)
c[1].markdown(svc("Crustdata", sv["crustdata"], "Finds and enriches companies"), unsafe_allow_html=True)
n = sv["n8n"]
c[2].markdown(f'<div class="cw-card"><h4>n8n</h4><div class="cw-muted" style="margin-bottom:.6rem">Schedules runs and delivers alerts</div>'
              f'<span class="cw-pill cw-{"ok" if n["reported_executions"] else "mute"}">{n["reported_executions"]} executions reported</span>'
              f'<div class="cw-muted" style="margin-top:.6rem">{"Last report " + esc(ui.fmt_time(n["last_reported"]["reported_at"])) if n["last_reported"] else "No workflow has reported in yet. Import and activate the workflows."}</div></div>', unsafe_allow_html=True)
if h["mode"] == "demo":
    ui.md('<div class="cw-muted">Demo mode makes no Olostep or Crustdata calls, so these show “Not configured” or “No calls yet” unless keys are set and live mode is on.</div>')

nt = h["notifications"]
ui.md("<h3 style='margin-top:1.6rem'>Notification delivery</h3>")
ui.stats_grid([(nt["pending"], "Pending"), (nt["retrying"], "Waiting to retry"), (nt["claimed"], "In flight"), (nt["sent"], "Sent"), (nt["dead"], "Dead-lettered")])
ui.md('<div class="cw-muted" style="margin:-.6rem 0 1rem">Delivery is at-least-once. If a worker crashes after sending but before confirming, the message can be sent again.</div>')
if h["mode"] == "demo":
    b = st.columns(3)
    if b[0].button("Deliver now (demo dispatcher)"):
        r = api.safe(api.post, "/notifications/deliver-local")
        if r:
            st.rerun()
    if b[1].button("Deliver now, first attempt fails"):
        if api.safe(api.post, "/notifications/deliver-local", fail_next=1):
            st.rerun()
events = (api.safe(api.get, "/notifications", limit=15) or {"notifications": []})["notifications"]
ui.card(ui.table(["Event", "Type", "Status", "Attempts", "Next attempt", "Last error", "Delivered via"],
                 [[esc(e["id"]), esc(e["event_type"]), ui.badge(e["status"]), esc(e["attempts"]), esc(ui.fmt_time(e["next_attempt_at"])) if e["status"] == "PENDING" else "—",
                   esc(e["last_error"] or "—"), esc(e["delivered_via"] or "—")] for e in events], "No notification events yet."))

ui.md("<h3 style='margin-top:1.6rem'>Monitoring runs and failures</h3>")
ui.card(ui.table(["Run key", "Started", "Trigger", "Status", "Ok / failed", "Opened", "Resolved"],
                 [[esc(r["run_key"]), esc(ui.fmt_time(r["started_at"])), esc(r["trigger"]), ui.badge(r["status"]), esc(f"{r['snapshots_ok']} / {r['snapshots_failed']}"),
                   esc(r["findings_opened"] + r["findings_reopened"]), esc(r["findings_resolved"])] for r in runs], "No runs yet."))
ui.card("<h4>Recent extraction failures</h4>" + ui.table(["When", "Product", "Reason"],
        [[esc(ui.fmt_time(f["observed_at"])), esc(f["product"]), esc(f["error"])] for f in h["monitoring_failures"]], "No failed extractions."))

ui.md("<h3 style='margin-top:1.6rem'>n8n executions</h3>")
ui.card(ui.table(["Reported", "Workflow", "Execution", "Status", "Summary"],
                 [[esc(ui.fmt_time(e["reported_at"])), esc(e["workflow"]), esc(e["execution_id"]), ui.badge("success" if e["status"] == "success" else "failed", e["status"]), esc(e["summary"] or "")]
                  for e in h["n8n_executions"]], "No executions reported yet. Workflows post here as they run."))
