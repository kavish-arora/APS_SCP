import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import streamlit as st
from src.delivery import delivery_table
from src import supply_chain as scp
from src.config import PRIORITY_COLOURS, PRIORITY_ORDER
from src import database as db
from src.state import init_state, ensure_plan, materials_view
from src.ui_components import inject_css, kpi_row, badge
from src.units import fmt_duration

init_state(); inject_css(); ss = st.session_state
plan = ensure_plan(); mv = materials_view(plan)
sch, uns, m, cal, raw = plan["schedule"], plan["unscheduled"], plan["metrics"], plan["calendar"], ss.raw

h1, h2 = st.columns([4, 1])
h1.title("Executive Dashboard")
h1.caption("Integrated Manufacturing Planning & Supply Chain Management")
if h2.button("Refresh", use_container_width=True): st.rerun()
st.markdown(f"**Planning date:** {cal.plan_start:%d %b %Y} &nbsp; " + badge("6 of 6 workbooks loaded", "real") + " &nbsp; "
            + badge(ss.settings.calendar_label().split(" - ")[0], "warn" if ss.settings.is_continuous else "real"), unsafe_allow_html=True)

orders = plan["orders"]
oc = m["order_completion"]
D = delivery_table(plan["tables"]["orders_all"], oc, mv["readiness"])
sched_qty = float(orders.set_index("order_id").running_meter[oc[oc.complete].order_id].sum())
kpi_row([("Total production orders", len(orders)), ("Total machines", len(raw["machine"])),
         ("Scheduled operations", len(sch)), ("Average machine utilisation", f"{m['avg_utilisation']:.0%}")])
kpi_row([("Scheduled production quantity", f"{sched_qty/1e6:.2f} M m", "Running metres of fully scheduled orders"),
         ("Orders not fully scheduled", m["incomplete_orders"]),
         ("At-risk orders (planned late)", m["tardy_orders"], "Planned completion after due date in the current schedule"),
         ("Material shortages", int((mv["summary"].status == "Shortage").sum()), "Materials that cannot cover scheduled demand (simulated stock data)")])

# ---- alerts: every one is computed from the current plan and inputs
alerts = []
cap = m["capacity"]
for r in cap[cap.status == "OVERLOADED"].itertuples():
    alerts.append(("error", f"Machine overloaded: {r.machine_code} has {r.busy_min_total/60:,.0f} h assigned against {r.net_available_min/60:,.0f} h available (load ratio {r.load_ratio:.2f}).", "app_pages/05_Resource_Management.py"))
if len(uns): alerts.append(("error", f"{len(uns)} operation(s) cannot be scheduled (no feasible machine available).", "app_pages/03_Production_Scheduling.py"))
if m["tardy_orders"]: alerts.append(("warning", f"Potential delivery delay: {m['tardy_orders']} order(s) planned past due date, {fmt_duration(m['total_tardiness_min'])} total tardiness.", "app_pages/03_Production_Scheduling.py"))
if m["ops_beyond_horizon"]: alerts.append(("warning", f"{m['ops_beyond_horizon']} operation(s) finish after the {ss.settings.horizon_days}-day planning horizon.", "app_pages/03_Production_Scheduling.py"))
un = db.unavailable_machines()
if un: alerts.append(("warning", f"Machine unavailable: {', '.join(sorted(un))}.", "app_pages/05_Resource_Management.py"))
if not ss.settings.enforce_colour_limit: alerts.append(("warning", "Printer colour capacity is not enforced: results are a relaxed-constraint sensitivity analysis.", "app_pages/12_Settings.py"))
for sev, text, target in scp.alerts(D, mv, plan):
    if "Capacity shortage" in text or "at risk" in text or "fulfilment" in text: alerts.append((sev, text, target))
alerts.append(("info", f"Speed unit is an unverified assumption ({ss.settings.speed_unit.replace('_', ' ')}); calendar: {ss.settings.calendar_label().split(' - ')[0]}.", "app_pages/12_Settings.py"))

for sev, text in mv["alerts"][:6]: alerts.append((sev if sev in ("error", "warning") else "info", text, "app_pages/07_MRP_Procurement.py"))
# ---- charts (all computed from the live plan)
orders_all = plan["tables"]["orders_all"]
oc2 = m["order_completion"].set_index("order_id")
def cat(o):
    if o.status_manual == "Completed": return "Completed"
    if o.status_manual == "In Progress": return "In Progress"
    if not o.include_in_schedule or not bool(oc2.complete.get(o.order_id, False)): return "Pending"
    return "Delayed" if bool(oc2.tardy.get(o.order_id, False)) else "Scheduled"
orders_all = orders_all.assign(cat=[cat(o) for o in orders_all.itertuples()])
CC = {"Scheduled": "#1769AA", "In Progress": "#169B8C", "Completed": "#269B70", "Pending": "#748094", "Delayed": "#D9534F"}
LY = dict(height=330, margin=dict(l=0, r=0, t=40, b=0), plot_bgcolor="#FFFFFF")
names = raw["machine"].set_index("Code")["Machine Name"].to_dict(); pn = raw["process"].set_index("Code")["Process"].to_dict()
g1, g2 = st.columns(2)
g1.plotly_chart(px.pie(orders_all.cat.value_counts().reindex(list(CC)).dropna().reset_index(), names="cat", values="count", hole=.5, color="cat", color_discrete_map=CC, title="Production order status").update_layout(**LY), use_container_width=True)
u = cap_ = m["capacity"].assign(M=lambda d: d.machine_code + " " + d.machine_code.map(names), U=lambda d: d.utilisation_schedule_window * 100)
g2.plotly_chart(px.bar(u, x="U", y="M", orientation="h", title="Machine utilisation (%)", color_discrete_sequence=["#169B8C"]).update_yaxes(autorange="reversed", title=None).update_layout(xaxis_title=None, **{**LY, "height": 420}), use_container_width=True)
g3, g4 = st.columns(2)
wl = sch.assign(Process=sch.process_code.map(pn), h=sch.duration_min / 60).groupby("Process", as_index=False).h.sum()
g3.plotly_chart(px.bar(wl, x="h", y="Process", orientation="h", title="Production workload by process (assigned hours)", color_discrete_sequence=["#1769AA"]).update_layout(xaxis_title=None, yaxis_title=None, **LY), use_container_width=True)
pr = orders_all.groupby("priority_level").size().reindex(PRIORITY_ORDER).fillna(0).reset_index(name="n")
g4.plotly_chart(px.bar(pr, x="priority_level", y="n", color="priority_level", color_discrete_map=PRIORITY_COLOURS, title="Order priority distribution").update_layout(showlegend=False, xaxis_title=None, yaxis_title=None, **LY), use_container_width=True)

st.subheader("Operational alerts")
for kind, text, target in alerts:
    a, b = st.columns([6, 1])
    getattr(a, kind)(text)
    if target: b.page_link(target, label="Open")

st.subheader("Recent activity")
act = db.recent_activity(15)
if act.empty: st.caption("No user actions recorded yet.")
else: st.dataframe(act.rename(columns={"ts": "Time", "module": "Module", "action": "Action", "detail": "Detail"}), hide_index=True, use_container_width=True)
