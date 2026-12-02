"""RivalSens AI — Streamlit entry point.  Run:  streamlit run frontend/app.py"""
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

st.set_page_config(page_title="RivalSens AI", page_icon="🛡️", layout="wide", initial_sidebar_state="collapsed")

from frontend.components import api, ui  # noqa: E402

ui.inject_css()
health = api.public_health()
top = st.columns([5, 2, 2])
top[0].markdown('<span class="cw-brand">RivalSens</span>', unsafe_allow_html=True)
if health:
    top[1].markdown(ui.badge("current" if health["mode"] == "live" else "stale_last_extraction_failed",
                             "Live mode" if health["mode"] == "live" else "Demo mode · fictional data"), unsafe_allow_html=True)
else:
    top[1].markdown(ui.badge("failed", "Backend offline"), unsafe_allow_html=True)
top[2].toggle("Midnight theme", key="midnight")

pages = [
    st.Page("views/dashboard.py", title="Dashboard", default=True),
    st.Page("views/discovery.py", title="Companies", url_path="companies"),
    st.Page("views/monitor.py", title="Products", url_path="products"),
    st.Page("views/findings.py", title="Findings", url_path="findings"),
    st.Page("views/regulatory.py", title="Regulatory", url_path="regulatory"),
    st.Page("views/system.py", title="System", url_path="system"),
]
st.navigation(pages, position="top").run()
