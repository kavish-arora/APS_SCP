import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from datetime import datetime, time
import pandas as pd
import plotly.express as px
import streamlit as st
from src import database as db
from src.state import init_state, ensure_plan
from src.ui_components import inject_css, page_header, kpi_row
from src.resource_impact import impact_preview
from src.schedule_validation import validate_schedule
from src.config import CAPACITY_PCT_RANGE
from src.units import fmt_duration

init_state(); inject_css(); ss = st.session_state
page_header("Resource Management", "Review machine availability and capacity, then preview how changes affect the schedule.")
plan = ensure_plan()
raw, cal, m, sch = ss.raw, plan["calendar"], plan["metrics"], plan["schedule"]
H = ss.settings.operating_hours_per_day
mach = raw["machine"].set_index("Code"); proc = raw["process"].set_index("Code")["Process"]
mp = plan["tables"]["machine_process_map"]
caps = mp.groupby("machine_code").process_code.apply(lambda s: ", ".join(proc[x] for x in s)).to_dict()
cap = m["capacity"].set_index("machine_code")
un, down, capset = db.unavailable_machines(), db.downtime_events(), db.capacities()
codes = list(mach.index)

if ss.get("res_msg"):
    getattr(st, ss.res_msg[0])(ss.res_msg[1]); ss.res_msg = None

# ---- live validation of the committed schedule against current availability and downtime
viol = validate_schedule(sch, plan["ops"], plan["orders"], cal, plan["unavailable"], plan["downtime_op"])
if viol: st.error(f"Schedule validation found {len(viol)} conflict(s) with machine availability:\n\n" + "\n".join(f"- {v}" for v in viol[:8]))
else: st.success(f"Schedule validation: no conflicts. {len(sch)} operations respect machine availability, downtime, eligibility and precedence.")
for lk in plan.get("rejected_locks", []):
    st.warning(f"Locked assignment order {lk['order_id']} op {lk['op_seq']} on {lk['machine_code']} could not be kept: {lk['reason']}.")
if len(plan["unscheduled"]):
    st.error(f"{len(plan['unscheduled'])} operation(s) are unscheduled because no feasible machine is available. See the Production Scheduling page for the list.")

avail = [c for c in codes if c not in un]
top = cap.utilisation_schedule_window.idxmax()
kpi_row([("Total machines", len(codes)), ("Available machines", len(avail)), ("Unavailable machines", len(un)),
         ("Average utilisation", f"{m['avg_utilisation']:.0%}"), ("Highest utilisation", f"{cap.utilisation_schedule_window.max():.0%}", f"Machine {top}")])

# ---- machine table
rows = []
for c in codes:
    r = cap.loc[c]
    status = "Unavailable" if c in un else ("Breakdown recorded" if (down.machine_code == c).any() else "Available")
    k = capset.get(c, {"hours": H, "pct": 100})
    rows.append({"Machine": c, "Name": mach.loc[c, "Machine Name"], "Capabilities": caps.get(c, "none"),
                 "Colour limit": "" if pd.isna(mach.loc[c, "Color"]) else str(int(mach.loc[c, "Color"])),
                 "Working h/day": k["hours"], "Capacity %": k["pct"], "Status": status,
                 "Scheduled (h)": round(r.busy_min_total / 60, 1), "Net available (h)": round(r.net_available_min / 60, 1),
                 "Utilisation": r.utilisation_schedule_window, "Load": r.status, "Bottleneck": bool(r.bottleneck)})
tbl = pd.DataFrame(rows)
st.dataframe(tbl, hide_index=True, use_container_width=True,
             column_config={"Utilisation": st.column_config.ProgressColumn(format="%.0f%%", min_value=0, max_value=1)})

# ---- charts
nm = tbl.Machine + " " + tbl.Name
c1, c2 = st.columns(2); c3, c4 = st.columns(2)
c1.plotly_chart(px.bar(tbl.assign(M=nm, U=tbl.Utilisation * 100), x="U", y="M", orientation="h", title="Machine utilisation (%)", color_discrete_sequence=["#169B8C"])
                .update_yaxes(autorange="reversed", title=None).update_layout(height=400, margin=dict(l=0, r=0, t=40, b=0)), use_container_width=True)
c2.plotly_chart(px.bar(tbl.assign(M=nm), x="Scheduled (h)", y="M", orientation="h", title="Machine workload (hours)", color_discrete_sequence=["#1769AA"])
                .update_yaxes(autorange="reversed", title=None).update_layout(height=400, margin=dict(l=0, r=0, t=40, b=0)), use_container_width=True)
pa = sch.assign(Process=sch.process_code.map(proc), Hours=sch.duration_min / 60).groupby(["Process", "machine_code"], as_index=False).Hours.sum()
c3.plotly_chart(px.bar(pa, x="Hours", y="Process", color="machine_code", orientation="h", title="Process-wise resource allocation (hours by machine)")
                .update_layout(height=360, margin=dict(l=0, r=0, t=40, b=0), legend_title="Machine"), use_container_width=True)
idle = cap.reset_index().assign(Idle=lambda d: d.idle_min_in_horizon / 60)
c4.plotly_chart(px.bar(idle, x="machine_code", y="Idle", title=f"Idle time within the {ss.settings.horizon_days}-day horizon (hours)", color_discrete_sequence=["#748094"])
                .update_layout(height=360, margin=dict(l=0, r=0, t=40, b=0), xaxis_title=None), use_container_width=True)

# ---- machine details
st.subheader("Machine details")
sel = st.selectbox("Machine", codes, format_func=lambda c: f"{c} {mach.loc[c, 'Machine Name']}", key="res_machine")
r = cap.loc[sel]; ops_all = plan["ops"]
elig = ops_all[(ops_all.machine_code == sel) & ops_all.feasible].drop_duplicates(["order_id", "op_seq"])
excl = ops_all[(ops_all.machine_code == sel) & ~ops_all.feasible].drop_duplicates(["order_id", "op_seq"])
kpi_row([("Capabilities", caps.get(sel, "none")), ("Eligible operations", len(elig), f"{len(excl)} more excluded by printer colour capacity" if len(excl) else None),
         ("Assigned operations", int((sch.machine_code == sel).sum())), ("Total workload", fmt_duration(r.busy_min_total)),
         ("Available capacity", fmt_duration(r.net_available_min)), ("Utilisation", f"{r.utilisation_schedule_window:.0%}" if pd.notna(r.utilisation_schedule_window) else "n/a")])
d1, d2 = st.columns(2)
with d1:
    st.caption("Assigned production operations")
    a = sch[sch.machine_code == sel].sort_values("start_min")[["operation_id", "process_code", "start_time", "end_time", "duration_min", "assignment_source"]]
    st.dataframe(a, hide_index=True, use_container_width=True, height=240)
with d2:
    st.caption("Recorded breakdown events")
    dm = down[down.machine_code == sel]
    if dm.empty: st.write("None recorded.")
    else:
        st.dataframe(dm[["id", "start", "end", "reason"]], hide_index=True, use_container_width=True, height=160)
        x1, x2 = st.columns([2, 1]); did = x1.selectbox("Event", dm.id.tolist(), key="del_down")
        if x2.button("Delete event"):
            db.delete_downtime(did); db.log_activity("Resource Management", "Breakdown event deleted", f"{sel} #{did}")
            ss.res_msg = ("info", "Breakdown removed; the schedule was recalculated."); st.rerun()

# ---- change controls: preview, then commit
st.subheader("Change availability, breakdowns or capacity")
t1, t2, t3 = st.tabs(["Availability", "Breakdown event", "Working hours and capacity"])
change = None
with t1:
    is_un = sel in un
    st.write(f"{sel} is currently **{'unavailable' if is_un else 'available'}**.")
    if st.button("Preview: mark available" if is_un else "Preview: mark unavailable", key="p_un"):
        change = {"type": "unavailable", "machine": sel, "value": not is_un}
with t2:
    b1, b2, b3 = st.columns(3)
    sd = b1.date_input("Start date", (cal.plan_start + pd.Timedelta(days=5)).date(), key="bd_sd")
    stt = b2.time_input("Start time", time(8, 0), key="bd_st", step=900)
    hrs = b3.number_input("Duration (hours of elapsed time)", 1.0, 24.0 * 120, 24.0, 1.0, key="bd_h")
    reason = st.text_input("Reason", "Breakdown", key="bd_r")
    s_ts = pd.Timestamp(datetime.combine(sd, stt)); e_ts = s_ts + pd.Timedelta(hours=hrs)
    lost = cal.to_op(e_ts) - cal.to_op(s_ts)
    st.caption(f"Window {s_ts:%d %b %H:%M} to {e_ts:%d %b %H:%M}; removes {fmt_duration(lost)} of operating time" + (" (falls outside operating hours, so nothing is lost)." if lost <= 0 else "."))
    if st.button("Preview breakdown impact", key="p_bd"):
        change = {"type": "downtime", "machine": sel, "start": s_ts, "end": e_ts, "reason": reason}
with t3:
    k = capset.get(sel, {"hours": H, "pct": 100.0})
    w1, w2 = st.columns(2)
    wh = w1.number_input(f"Working hours/day (plant calendar: {H:g})", 1.0, float(H), float(min(k["hours"], H)), 0.5, key=f"wh_{sel}")
    cp = w2.slider("Capacity adjustment (%)", CAPACITY_PCT_RANGE[0], CAPACITY_PCT_RANGE[1], int(k["pct"]), key=f"cp_{sel}")
    st.caption("Capacity changes scale machine throughput and recalculate affected operation durations.")
    if st.button("Preview capacity impact", key="p_cap"):
        change = {"type": "capacity", "machine": sel, "hours": wh, "pct": cp}

if change:
    with st.spinner("Rescheduling with the change applied..."):
        ss.res_preview = impact_preview(
            raw, ss.settings, plan, change, ss.rule, ss.objective, ss.get("objective_weights"),
            ss.get("weighted_iterations", 150),
        )

pv = ss.get("res_preview")
if pv:
    ch, s = pv["change"], pv["summary"]
    label = {"unavailable": "Mark %s %s" % (ch["machine"], "unavailable" if ch.get("value") else "available"),
             "downtime": f"Breakdown on {ch['machine']}", "capacity": f"Capacity change on {ch['machine']}"}[ch["type"]]
    with st.container(border=True):
        st.markdown(f"**Impact preview: {label}** (not saved yet)")
        kpi_row([("Operations directly affected", s["ops_directly_affected"]), ("Operations changed", s["ops_changed"]),
                 ("Orders affected", s["orders_affected"]), ("Machines affected", ", ".join(s["machines_affected"]) or "none")])
        kpi_row([("Makespan", fmt_duration(s["makespan_after"]), f"{fmt_duration(s['makespan_after'] - s['makespan_before'])} vs now"),
                 ("Total tardiness", fmt_duration(s["tardiness_after"]), f"{fmt_duration(s['tardiness_after'] - s['tardiness_before'])} vs now"),
                 ("Unscheduled operations", s["unscheduled_after"], f"{s['unscheduled_after'] - s['unscheduled_before']:+d} vs now"),
                 ("Avg utilisation", f"{s['util_after']:.0%}", f"{(s['util_after'] - s['util_before']) * 100:+.1f} pts"),
                 ("Bottleneck", s["bottleneck_after"] or "n/a", f"now {s['bottleneck_before']}")])
        if not pv["unscheduled"].empty:
            st.error(f"{len(pv['unscheduled'])} operation(s) cannot be scheduled under this change:")
            st.dataframe(pv["unscheduled"], hide_index=True, use_container_width=True, height=180)
        for lk in pv["rejected_locks"]:
            st.warning(f"Locked assignment order {lk['order_id']} op {lk['op_seq']} would be dropped: {lk['reason']}.")
        v2 = validate_schedule(pv["scenario"]["schedule"], pv["scenario"]["ops"], pv["scenario"]["orders"], pv["scenario"]["calendar"],
                               pv["scenario"]["unavailable"], pv["scenario"]["downtime_op"])
        (st.error if v2 else st.success)("Revised schedule validation: " + (f"{len(v2)} conflict(s)." if v2 else "no conflicts."))
        if len(pv["table"]):
            st.dataframe(pv["table"].drop(columns="operation_id"), hide_index=True, use_container_width=True, height=260)
        k1, k2 = st.columns(2)
        if k1.button("Commit change and reschedule", type="primary", use_container_width=True):
            if ch["type"] == "unavailable": db.set_machine_unavailable(ch["machine"], ch["value"])
            elif ch["type"] == "downtime": db.add_downtime(ch["machine"], ch["start"], ch["end"], ch.get("reason", ""))
            else:
                if ch["hours"] >= H and ch["pct"] == 100: db.clear_capacity(ch["machine"])
                else: db.set_capacity(ch["machine"], ch["hours"], ch["pct"])
            db.log_activity("Resource Management", {"unavailable": "Machine availability modified", "downtime": "Breakdown event added", "capacity": "Machine capacity modified"}[ch["type"]], label)
            ss.res_preview = None
            ss.res_msg = ("success", f"Committed: {label}. All modules now use the recalculated schedule.")
            st.rerun()
        if k2.button("Discard preview", use_container_width=True):
            ss.res_preview = None; st.rerun()
