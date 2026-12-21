import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import streamlit as st
from src import database as db
from src.state import init_state
from src.ui_components import inject_css, page_header
from src.settings import PlanningSettings, SPEED_UNITS
from src.config import PRIORITY_LEVELS, PRIORITY_COLOURS

init_state(); inject_css()
page_header("Settings", "Configure the planning calendar, machine units and production constraints.")
cur = st.session_state.settings

with st.form("settings_form"):
    st.subheader("Planning calendar")
    c1, c2, c3, c4 = st.columns(4)
    hours = c1.number_input("Operating hours/day", 1.0, 24.0, float(cur.operating_hours_per_day), 0.5)
    days = c2.number_input("Operating days/week", 1, 7, int(cur.operating_days_per_week))
    start_h = c3.number_input("Daily start hour", 0.0, 23.0, float(cur.day_start_hour), 0.5)
    horizon = c4.number_input("Planning horizon (days)", 1, 400, int(cur.horizon_days))
    ps = st.date_input("Planning start date (blank = earliest order release)", value=pd.Timestamp(cur.plan_start).date() if cur.plan_start else None)

    st.subheader("Units and constraints")
    u1, u2 = st.columns(2)
    unit = u1.selectbox("Machine speed unit", list(SPEED_UNITS), index=list(SPEED_UNITS).index(cur.speed_unit),
                        format_func=lambda k: SPEED_UNITS[k]["label"])
    custom = u2.number_input("Custom factor (metres per minute per workbook unit)", 0.0001, 1000.0, float(cur.speed_custom_factor), format="%.4f", disabled=unit != "custom")
    setup = st.checkbox("Include machine setup time in operation durations", value=cur.include_setup)
    colour = st.checkbox("Enforce Printer Colour Capacity", value=cur.enforce_colour_limit,
                         help="When on, a printer must meet the product's colour requirement. When off, this eligibility check is skipped.")
    st.markdown("**Application priority scale**")
    st.dataframe(pd.DataFrame([{"Priority": v, "Level": n, "Colour": PRIORITY_COLOURS[n]} for v, n in PRIORITY_LEVELS.items()]), hide_index=True)
    st.caption("Priority is assigned per order and can be changed on the Orders page.")
    prio = "HIGHER_IS_MORE_URGENT"
    saved = st.form_submit_button("Save settings", type="primary")

if saved:
    new = PlanningSettings(hours, int(days), start_h, int(horizon), pd.Timestamp(ps).isoformat() if ps else None,
                           unit, float(custom), setup, colour, prio)
    try:
        new.validate()
        st.session_state.settings = new
        db.save_settings(new.to_dict()); db.log_activity("Settings", "Settings changed", new.calendar_label())
        st.success("Settings saved.")
    except ValueError as e:
        st.error(str(e))
