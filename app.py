import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import streamlit as st
from src.state import init_state
from src.ui_components import inject_css

st.set_page_config(page_title="APS&SCP", page_icon=":material/factory:", layout="wide")
init_state(); inject_css()

PAGES = {
    "Dashboard": [
        st.Page("app_pages/01_Executive_Dashboard.py", title="Overview", icon=":material/dashboard:", default=True),
    ],
    "Planning & Scheduling": [
        st.Page("app_pages/02_Production_Orders.py", title="Orders", icon=":material/assignment:"),
        st.Page("app_pages/03_Production_Scheduling.py", title="Schedule", icon=":material/calendar_month:"),
        st.Page("app_pages/04_Schedule_Optimisation.py", title="Analysis & What-if", icon=":material/insights:"),
        st.Page("app_pages/05_Resource_Management.py", title="Resources", icon=":material/precision_manufacturing:"),
    ],
    "Materials": [
        st.Page("app_pages/06_Inventory_Management.py", title="Inventory", icon=":material/inventory_2:"),
        st.Page("app_pages/07_MRP_Procurement.py", title="MRP & Procurement", icon=":material/receipt_long:"),
    ],
    "Monitor & Control": [
        st.Page("app_pages/09_Delivery_Management.py", title="Delivery", icon=":material/local_shipping:"),
        st.Page("app_pages/08_Supply_Chain_Planning.py", title="Supply Chain", icon=":material/account_tree:"),
        st.Page("app_pages/10_KPI_Analytics.py", title="KPI Analytics", icon=":material/query_stats:"),
    ],
    "Workspace": [
        st.Page("app_pages/00_Demo_Mode.py", title="Guided Demo", icon=":material/slideshow:"),
        st.Page("app_pages/11_Data_Management.py", title="Data & Integrity", icon=":material/fact_check:"),
        st.Page("app_pages/12_Settings.py", title="Settings", icon=":material/settings:"),
    ],
}
nav = st.navigation(PAGES, expanded=True)
with st.sidebar:
    with st.container(key="sidebar-brand"):
        logo_col, title_col = st.columns([1, 4], vertical_alignment="center")
        logo_col.image(
            str(pathlib.Path(__file__).resolve().parent / "assets" / "logo.png"),
            width=42,
            alt="APS&SCP logo",
        )
        title_col.markdown("**APS&SCP**")
        title_col.caption("Plan production, materials & deliveries.")
nav.run()
