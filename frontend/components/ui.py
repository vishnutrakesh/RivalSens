"""Design system helpers. All dynamic text is HTML-escaped: page content is untrusted."""
from __future__ import annotations

import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

LIGHT = dict(bg="#fbfbfd", card="#ffffff", ink="#1d1d1f", ink2="#6e6e73", line="rgba(0,0,0,.08)", soft="#f5f5f7",
             accent="#0071e3", ok="#1d7f3a", okbg="#e8f6ec", warn="#a15200", warnbg="#fff3e0", bad="#c4001a", badbg="#fdeaec",
             info="#0058b0", infobg="#e8f1fc", mute="#6e6e73", mutebg="#f0f0f3", shadow="0 1px 2px rgba(0,0,0,.04), 0 8px 30px rgba(0,0,0,.04)")
DARK = dict(bg="#0b1220", card="#121a2b", ink="#f2f4f8", ink2="#9aa6bd", line="rgba(255,255,255,.09)", soft="#182238",
            accent="#4aa3ff", ok="#5fd38a", okbg="rgba(95,211,138,.12)", warn="#ffb454", warnbg="rgba(255,180,84,.12)",
            bad="#ff7a8a", badbg="rgba(255,122,138,.12)", info="#7db8ff", infobg="rgba(74,163,255,.12)", mute="#9aa6bd",
            mutebg="rgba(255,255,255,.06)", shadow="0 1px 2px rgba(0,0,0,.3)")

KIND = {  # status -> (css kind, label)
    "OPEN": ("bad", "Open"), "UNDER_REVIEW": ("warn", "Under review"), "RESOLVED": ("ok", "Resolved"),
    "CHECK_PASSED": ("ok", "Check passed"), "POTENTIAL_DISCREPANCY": ("bad", "Potential discrepancy"),
    "NEEDS_HUMAN_REVIEW": ("warn", "Needs human review"), "INSUFFICIENT_EVIDENCE": ("mute", "Insufficient evidence"),
    "UPCOMING_OBLIGATION": ("info", "Upcoming obligation"), "NOT_APPLICABLE": ("mute", "Not applicable"),
    "high": ("bad", "High"), "medium": ("warn", "Medium"), "low": ("mute", "Low"),
    "proposed": ("info", "Proposed"), "announced": ("info", "Announced"), "upcoming": ("info", "Upcoming"),
    "effective": ("ok", "Effective"), "superseded": ("mute", "Superseded"), "requires_verification": ("warn", "Requires verification"),
    "PENDING_REVIEW": ("warn", "Pending review"), "REVIEWED": ("ok", "Reviewed"), "REJECTED": ("mute", "Rejected"),
    "PENDING": ("warn", "Pending"), "CLAIMED": ("info", "In flight"), "SENT": ("ok", "Sent"), "DEAD": ("bad", "Dead-lettered"),
    "ok": ("ok", "Extracted"), "failed": ("bad", "Extraction failed"), "success": ("ok", "Success"), "partial": ("warn", "Partial"),
    "healthy": ("ok", "Healthy"), "degraded": ("warn", "Degraded"), "failing": ("bad", "Failing"), "no_runs": ("mute", "No runs yet"),
    "current": ("ok", "Current"), "stale_last_extraction_failed": ("warn", "Stale: last extraction failed"), "never_observed": ("mute", "Not observed yet"),
}


def esc(x) -> str:
    return html.escape("" if x is None else str(x))


def theme() -> dict:
    return DARK if st.session_state.get("midnight") else LIGHT


def inject_css() -> None:
    t = theme()
    st.markdown(f"""<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
:root {{ --bg:{t['bg']}; --card:{t['card']}; --ink:{t['ink']}; --ink2:{t['ink2']}; --line:{t['line']}; --soft:{t['soft']}; --accent:{t['accent']}; }}
html, body, [class*="css"], .stApp {{ font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Inter","Helvetica Neue",Arial,sans-serif !important; color:var(--ink); -webkit-font-smoothing:antialiased; }}
.stApp {{ background:var(--bg); }}
header[data-testid="stHeader"] {{ background:color-mix(in srgb, var(--bg) 82%, transparent); backdrop-filter:saturate(180%) blur(20px); border-bottom:1px solid var(--line); }}
[data-testid="stSidebar"], [data-testid="collapsedControl"] {{ display:none; }}
.block-container {{ max-width:1080px; padding-top:4.2rem; padding-bottom:5rem; }}
h1,h2,h3,h4 {{ color:var(--ink) !important; letter-spacing:-0.022em; font-weight:600; }}
p, li, label, .stMarkdown {{ color:var(--ink); }}
.cw-brand {{ font-weight:600; letter-spacing:-0.01em; font-size:1.05rem; }}
.cw-hero h1 {{ font-size:3.1rem; line-height:1.04; letter-spacing:-0.035em; font-weight:700; margin:.2rem 0 .6rem; }}
.cw-hero p {{ font-size:1.2rem; color:var(--ink2); max-width:640px; line-height:1.45; margin:0; }}
.cw-page-title {{ font-size:2.3rem; font-weight:700; letter-spacing:-0.03em; margin:.1rem 0 .3rem; line-height:1.1; }}
.cw-sub {{ color:var(--ink2); font-size:1.05rem; max-width:680px; line-height:1.45; margin-bottom:1.6rem; }}
.cw-card {{ background:var(--card); border:1px solid var(--line); border-radius:18px; padding:1.25rem 1.4rem; box-shadow:{t['shadow']}; margin-bottom:1rem; }}
.cw-card h4 {{ margin:0 0 .5rem; font-size:1.05rem; }}
.cw-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(250px,1fr)); gap:14px; margin:1.4rem 0; }}
.cw-stat {{ background:var(--card); border:1px solid var(--line); border-radius:18px; padding:1.1rem 1.2rem; box-shadow:{t['shadow']}; }}
.cw-stat .n {{ font-size:2.4rem; font-weight:700; letter-spacing:-0.035em; line-height:1.05; }}
.cw-stat .l {{ color:var(--ink2); font-size:.86rem; margin-top:.25rem; }}
.cw-pill {{ display:inline-block; padding:.18rem .62rem; border-radius:999px; font-size:.78rem; font-weight:500; white-space:nowrap; }}
.cw-ok {{ color:{t['ok']}; background:{t['okbg']}; }} .cw-warn {{ color:{t['warn']}; background:{t['warnbg']}; }}
.cw-bad {{ color:{t['bad']}; background:{t['badbg']}; }} .cw-info {{ color:{t['info']}; background:{t['infobg']}; }}
.cw-mute {{ color:{t['mute']}; background:{t['mutebg']}; }}
.cw-banner {{ border-radius:14px; padding:.8rem 1.1rem; font-size:.94rem; margin:.4rem 0 1.2rem; border:1px solid var(--line); }}
.cw-banner.demo {{ background:{t['warnbg']}; color:{t['warn']}; }} .cw-banner.live {{ background:{t['okbg']}; color:{t['ok']}; }}
div[data-testid="stMarkdownContainer"] table.cw {{ width:100%; border-collapse:collapse; font-size:.92rem; border:none !important; }}
div[data-testid="stMarkdownContainer"] table.cw th, div[data-testid="stMarkdownContainer"] table.cw td {{ border-left:none !important; border-right:none !important; border-top:none !important; background:transparent !important; }}
table.cw th {{ text-align:left; color:var(--ink2); font-weight:500; padding:.55rem .6rem; border-bottom:1px solid var(--line); font-size:.84rem; }}
table.cw td {{ padding:.7rem .6rem; border-bottom:1px solid var(--line); vertical-align:top; }}
table.cw tr:last-child td {{ border-bottom:none; }}
.cw-kv {{ display:grid; grid-template-columns:150px 1fr; gap:.45rem 1rem; font-size:.94rem; }}
.cw-kv .k {{ color:var(--ink2); }}
.cw-cmp {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
.cw-cmp > div {{ background:var(--soft); border-radius:14px; padding:.9rem 1.1rem; }}
.cw-cmp .h {{ color:var(--ink2); font-size:.82rem; margin-bottom:.25rem; }} .cw-cmp .v {{ font-size:1.25rem; font-weight:600; letter-spacing:-0.02em; word-break:break-word; }}
.cw-evidence {{ background:var(--soft); border-radius:12px; padding:.8rem 1rem; font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:.85rem; white-space:pre-wrap; word-break:break-word; }}
.cw-muted {{ color:var(--ink2); font-size:.9rem; }}
.cw-item {{ padding:.7rem 0; border-bottom:1px solid var(--line); }} .cw-item:last-child {{ border-bottom:none; }}
.stButton > button, .stDownloadButton > button {{ border-radius:999px; border:1px solid var(--line); padding:.45rem 1.15rem; font-weight:500; background:var(--card); color:var(--ink); transition:background .15s; }}
.stButton > button:hover {{ border-color:var(--accent); color:var(--accent); }}
.stButton > button[kind="primary"] {{ background:var(--accent); color:#fff; border-color:var(--accent); }}
.stButton > button[kind="primary"] p, .stButton > button[kind="primary"] div {{ color:#fff !important; }}
.stButton > button[kind="primary"]:hover {{ filter:brightness(1.08); color:#fff; }}
.stButton > button:focus-visible, a:focus-visible {{ outline:3px solid color-mix(in srgb, var(--accent) 45%, transparent); outline-offset:2px; }}
[data-testid="stExpander"] {{ border:1px solid var(--line); border-radius:16px; background:var(--card); box-shadow:{t['shadow']}; }}
[data-testid="stExpander"] summary p {{ font-weight:500; }}
div[data-baseweb="input"], div[data-baseweb="select"] > div, textarea {{ border-radius:12px !important; }}
.stTabs [data-baseweb="tab-list"] {{ gap:1.2rem; border-bottom:1px solid var(--line); }}
@media (prefers-reduced-motion: reduce) {{ * {{ transition:none !important; animation:none !important; }} }}
@media (max-width:700px) {{ .cw-hero h1 {{ font-size:2.2rem; }} .cw-cmp {{ grid-template-columns:1fr; }} .cw-kv {{ grid-template-columns:1fr; }} }}
</style>""", unsafe_allow_html=True)


def local_tz() -> ZoneInfo:
    try:
        return ZoneInfo(st.context.timezone or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def fmt_time(ts: str | None) -> str:
    if not ts:
        return "—"
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(local_tz())
        return dt.strftime("%d %b %Y, %H:%M")
    except ValueError:
        return esc(ts)


def badge(status: str | None, label: str | None = None) -> str:
    kind, default = KIND.get(status or "", ("mute", status or "—"))
    return f'<span class="cw-pill cw-{kind}">{esc(label or default)}</span>'


def md(htmltext: str) -> None:
    st.markdown(htmltext, unsafe_allow_html=True)


def page_header(title: str, sub: str = "") -> None:
    md(f'<div class="cw-page-title">{esc(title)}</div><div class="cw-sub">{esc(sub)}</div>')


def stat(n, label: str) -> str:
    return f'<div class="cw-stat"><div class="n">{esc(n)}</div><div class="l">{esc(label)}</div></div>'


def stats_grid(items: list[tuple]) -> None:
    md('<div class="cw-grid">' + "".join(stat(n, l) for n, l in items) + "</div>")


def card(inner_html: str) -> None:
    md(f'<div class="cw-card">{inner_html}</div>')


def table(headers: list[str], rows: list[list[str]], empty: str = "Nothing here yet.") -> str:
    """rows contain ALREADY-SAFE html strings (use esc()/badge())."""
    if not rows:
        return f'<div class="cw-muted">{esc(empty)}</div>'
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="cw"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def kv(pairs: list[tuple[str, str]]) -> str:
    return '<div class="cw-kv">' + "".join(f'<div class="k">{esc(k)}</div><div>{v}</div>' for k, v in pairs) + "</div>"


def compare(expected, observed, left="Approved reference", right="Observed on page") -> str:
    return (f'<div class="cw-cmp"><div><div class="h">{esc(left)}</div><div class="v">{esc(expected)}</div></div>'
            f'<div><div class="h">{esc(right)}</div><div class="v">{esc(observed)}</div></div></div>')


def mode_banner(mode: str) -> None:
    if mode == "demo":
        md('<div class="cw-banner demo"><b>Demo mode.</b> Every company, product and page here is fictional and clearly labelled. '
           'Nothing is fetched from the internet and nothing is mixed with live evidence.</div>')
    else:
        md('<div class="cw-banner live"><b>Live mode.</b> Evidence comes from real Olostep extractions and Crustdata lookups.</div>')
