import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import streamlit as st
from src import database as db
from src.state import init_state
from src.ui_components import inject_css, page_header
from src.settings import PlanningSettings, SPEED_UNITS, ASSUMPTIONS
from src.config import PRIORITY_LEVELS, PRIORITY_COLOURS

init_state(); inject_css()
page_header("Settings", "Planning calendar, units and modelling assumptions. Saving recalculates capacity, utilisation, makespan, bottleneck status and tardiness.")
cur = st.session_state.settings

with st.form("settings_form"):
    st.subheader("Planning calendar")
    c1, c2, c3, c4 = st.columns(4)
    hours = c1.number_input("Operating hours/day", 1.0, 24.0, float(cur.operating_hours_per_day), 0.5)
    days = c2.number_input("Operating days/week", 1, 7, int(cur.operating_days_per_week))
    start_h = c3.number_input("Daily start hour", 0.0, 23.0, float(cur.day_start_hour), 0.5)
    horizon = c4.number_input("Planning horizon (days)", 1, 400, int(cur.horizon_days))
    st.caption("Default is continuous 24 h x 7 d operation: a modelling assumption, not an actual factory operating schedule. Operating days count from Monday.")
    ps = st.date_input("Planning start date (blank = earliest order release)", value=pd.Timestamp(cur.plan_start).date() if cur.plan_start else None)

    st.subheader("Units and constraints")
    u1, u2 = st.columns(2)
    unit = u1.selectbox("Machine speed unit (unverified assumption)", list(SPEED_UNITS), index=list(SPEED_UNITS).index(cur.speed_unit),
                        format_func=lambda k: SPEED_UNITS[k]["label"])
    custom = u2.number_input("Custom factor (metres per minute per workbook unit)", 0.0001, 1000.0, float(cur.speed_custom_factor), format="%.4f", disabled=unit != "custom")
    st.caption("Setup time is in minutes (supported by the associated paper). The speed unit is not stated in the workbooks, so original values are kept and the unit is a setting.")
    setup = st.checkbox("Include machine setup time in operation durations", value=cur.include_setup)
    colour = st.checkbox("Enforce Printer Colour Capacity", value=cur.enforce_colour_limit,
                         help="ON: a printer is eligible only if its Color value >= the product's colour count. OFF: constraint ignored (relaxed sensitivity analysis, not a verified feasible plan). The meaning of Color is a modelling assumption needing validation.")
    st.markdown("**Priority scale (frozen application convention)**")
    st.dataframe(pd.DataFrame([{"Priority": v, "Level": n, "Colour": PRIORITY_COLOURS[n]} for v, n in PRIORITY_LEVELS.items()]), hide_index=True)
    st.caption("The original Prioritas column is undocumented and is kept unchanged. The application priority starts equal to it and can be edited per order.")
    prio = "HIGHER_IS_MORE_URGENT"
    saved = st.form_submit_button("Save settings", type="primary")

if saved:
    new = PlanningSettings(hours, int(days), start_h, int(horizon), pd.Timestamp(ps).isoformat() if ps else None,
                           unit, float(custom), setup, colour, prio)
    try:
        new.validate()
        st.session_state.settings = new
        db.save_settings(new.to_dict()); db.log_activity("Settings", "Settings changed", new.calendar_label())
        st.success("Settings saved. All plans recalculate from these values.")
    except ValueError as e:
        st.error(str(e))

st.subheader("Assumption register")
st.dataframe(pd.DataFrame([{"Item": k.replace("_", " "), "Current basis": v["value"], "Status": v["status"], "Note": v["note"]} for k, v in ASSUMPTIONS.items()]),
             hide_index=True, use_container_width=True)
