"""Entry point:  streamlit run frontend/app.py

The interface is in ui.py. Streamlit keeps app.py in memory and only notices a new version while somebody has the app open,
so after a push the old app.py could run next to the new style.css. This small file does not change, and it loads ui.py
again whenever ui.py has changed.
"""
from pathlib import Path

import streamlit as st

UI = Path(__file__).with_name("ui.py")


@st.cache_resource(show_spinner=False, max_entries=1)
def load(version):
    return compile(UI.read_text(encoding="utf-8"), str(UI), "exec")


exec(load(UI.stat().st_mtime_ns), globals())
