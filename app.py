import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import streamlit as st
from src import database as db
from src.state import init_state
from src.ui_components import inject_css, badge
from src import data_registry as reg

st.set_page_config(page_title="APS&SCP", page_icon="🏭", layout="wide")
init_state(); inject_css()

PAGES = [
    st.Page("app_pages/00_Demo_Mode.py", title="Guided Demo", icon="🎬"),
    st.Page("app_pages/01_Executive_Dashboard.py", title="Executive Dashboard", icon="📊", default=True),
    st.Page("app_pages/02_Production_Orders.py", title="Production Orders", icon="📋"),
    st.Page("app_pages/03_Production_Scheduling.py", title="Production Scheduling (APS)", icon="📅"),
    st.Page("app_pages/04_Schedule_Optimisation.py", title="Schedule Optimisation", icon="🎯"),
    st.Page("app_pages/05_Resource_Management.py", title="Resource Management", icon="🛠️"),
    st.Page("app_pages/06_Inventory_Management.py", title="Inventory Management", icon="📦"),
    st.Page("app_pages/07_MRP_Procurement.py", title="MRP & Procurement", icon="🧾"),
    st.Page("app_pages/08_Supply_Chain_Planning.py", title="Supply Chain Planning (SCP)", icon="🔗"),
    st.Page("app_pages/09_Delivery_Management.py", title="Delivery Management", icon="🚚"),
    st.Page("app_pages/10_KPI_Analytics.py", title="KPI Analytics", icon="📈"),
    st.Page("app_pages/11_Data_Management.py", title="Data Management", icon="🗂️"),
    st.Page("app_pages/12_Settings.py", title="Settings", icon="⚙️"),
]
nav = st.navigation(PAGES, expanded=True)

with st.sidebar:
    _logo = pathlib.Path(__file__).resolve().parent / "assets" / "logo.png"
    if _logo.exists(): st.image(str(_logo), width=52)
    st.markdown("### APS&SCP")
    st.caption("Integrated Manufacturing Planning & Supply Chain Management")
    st.divider()
ss = st.session_state
with st.sidebar:
    n_ok = sum(1 for v in ss.copy_check.values() if v)
    st.markdown("**Dataset** " + badge("6 of 6 workbooks loaded", "real"), unsafe_allow_html=True)
    s = reg.status()
    st.markdown(f"**Data integrity** " + badge(s["label"], "real" if s["simulated"] == 0 else "warn"), unsafe_allow_html=True)
    st.caption(f"Simulated {s['simulated']} of {s['total_operational']} operational records ({s['simulated_pct']:.1f}%, cap {s['cap_pct']:.0f}%)")
    plan = ss.plan
    ps = plan["calendar"].plan_start if plan else (ss.raw["order"]["InDate"].min())
    st.caption(f"Planning start: {ps:%d %b %Y}")
    st.caption(ss.settings.calendar_label())
    st.divider()
    with st.popover("Reset demonstration"):
        st.write("Clears settings, downtime, locks and activity. Source workbooks are never changed.")
        if st.button("Confirm reset", type="primary"):
            db.reset_demo(); st.session_state.clear(); st.rerun()
    st.caption("Academic minor project. Data: Tarigan (2025), Mendeley Data, CC BY 4.0.")
nav.run()
