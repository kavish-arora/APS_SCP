import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
import plotly.express as px
import streamlit as st
from src import database as db
from datetime import datetime
from src.state import init_state, generate_plan, mark_inputs_current
from src.planning import recompute_metrics
from src.schedule_validation import validate_edit, apply_edit, validate_schedule
from src.ui_components import inject_css, page_header, kpi_row, badge
from src.scheduling_rules import RULES, RULE_LABELS, DEFAULT_WEIGHTS
from src.scheduling.cpsat_optimizer import (
    OBJECTIVE_LABELS, OBJECTIVE_ORDER, OBJECTIVE_PRESETS,
)
from src.config import PRIORITY_COLOURS, PRIORITY_ORDER, priority_label
from src.exports import to_csv_bytes, to_excel_bytes
from src.units import fmt_duration

init_state(); inject_css(); ss = st.session_state
page_header("Production Scheduling (APS)", "Choose a scheduling method and its inputs, then explicitly generate a finite-capacity plan.")


def _apply_schedule_preset():
    selected = st.session_state.schedule_preset_input
    for key, value in OBJECTIVE_PRESETS[selected].items():
        st.session_state[f"schedule_weight_{key}"] = value


# ---- controls
prio_ok = True
if ss.get("schedule_editor_active_rule") != ss.rule:
    ss.schedule_rule_input = (
        "WEIGHTED"
        if "schedule_editor_active_rule" not in ss and ss.rule == "FCFS"
        else ss.rule
    )
    ss.schedule_machine_objective_input = ss.objective
    for key in OBJECTIVE_ORDER:
        ss[f"schedule_weight_{key}"] = ss.objective_weights.get(
            key, OBJECTIVE_PRESETS["Balanced"][key],
        )
    ss.schedule_editor_active_rule = ss.rule
if "schedule_preset_input" not in ss:
    ss.schedule_preset_input = "Balanced"

with st.container(border=True):
    c1, c2 = st.columns(2)
    rules = [r for r in RULES if r != "PRIORITY" or prio_ok] + ["WEIGHTED"]
    selected_rule = c1.selectbox(
        "Scheduling algorithm", rules, format_func=RULE_LABELS.get, key="schedule_rule_input",
    )
    if selected_rule == "WEIGHTED":
        selected_objective = "makespan"
        c2.caption(
            "Positive makespan and balance weights also guide machine assignment; "
            "if both are zero, earliest completion is used."
        )
    else:
        selected_objective = c2.selectbox(
            "Machine selection objective", ["makespan", "balance"],
            format_func={
                "makespan": "Earliest completion (min makespan)",
                "balance": "Balance machine workload",
            }.get,
            key="schedule_machine_objective_input",
        )
    dispatch_weights = None
    objective_weights = {
        key: float(ss.get(
            f"schedule_weight_{key}",
            ss.objective_weights.get(key, OBJECTIVE_PRESETS["Balanced"][key]),
        ))
        for key in OBJECTIVE_ORDER
    }
    if selected_rule == "PRIORITY":
        with st.expander("Priority score weights"):
            st.caption("Set the relative importance of order urgency, due-date risk, shorter processing times and machine availability.")
            w = st.columns(4)
            dispatch_weights = {
                key: w[i].slider(
                    key.replace("_", " "), 0.0, 1.0, DEFAULT_WEIGHTS[key], 0.05,
                    key=f"w_{key}",
                )
                for i, key in enumerate(DEFAULT_WEIGHTS)
            }
    elif selected_rule == "WEIGHTED":
        st.caption(
            "The exact CP-SAT solver minimizes a scaled weighted sum of these objectives. "
            "The current schedule is used as the stability reference."
        )
        st.selectbox(
            "Objective preset", list(OBJECTIVE_PRESETS), key="schedule_preset_input",
            on_change=_apply_schedule_preset,
        )
        for row_start in (0, 3):
            objective_cols = st.columns(3)
            for index, key in enumerate(OBJECTIVE_ORDER[row_start:row_start + 3]):
                objective_weights[key] = objective_cols[index].slider(
                    f"{OBJECTIVE_LABELS[key]} weight",
                    0.0,
                    1.0,
                    key=f"schedule_weight_{key}",
                    help="Weights are relative; their ratios determine the trade-off.",
                )
        time_limit_s = st.slider(
            "Solver time limit (seconds)", 5, 120, 30, 5,
            key="schedule_time_limit_input",
        )
        gap = st.slider(
            "Relative gap limit", 0.0, 0.10, 0.01, 0.005,
            key="schedule_gap_input",
            help="The solver can stop once the incumbent is within this relative gap of its best bound.",
        )
        if not any(objective_weights.values()):
            st.warning("Set at least one objective weight above zero before generating a schedule.")

    go = st.button(
        "GENERATE SCHEDULE",
        type="primary",
        disabled=selected_rule == "WEIGHTED" and not any(objective_weights.values()),
        key="generate_schedule",
    )

if go:
    try:
        if selected_rule == "WEIGHTED":
            progress = st.progress(0, text="Preparing weighted schedule")
            plan = generate_plan(
                selected_rule, selected_objective, objective_weights=objective_weights,
                time_limit_s=time_limit_s, gap=gap,
                progress_callback=lambda fraction, message: progress.progress(
                    fraction, text=message,
                ),
            )
        else:
            with st.spinner("Generating schedule..."):
                plan = generate_plan(
                    selected_rule, selected_objective, weights=dispatch_weights,
                )
    except ValueError as exc:
        st.error(f"Could not generate the schedule: {exc}")
        plan = ss.plan
    else:
        db.log_activity(
            "Production Scheduling", "Schedule regenerated",
            f"{selected_rule}, {selected_objective}",
        )
else:
    plan = ss.plan

if plan is None:
    st.info("Choose the scheduling method and inputs above, then select **GENERATE SCHEDULE**.")
    st.stop()

if (selected_rule, selected_objective) != (ss.rule, ss.objective):
    st.info(
        f"Your selections are not active yet. The page is showing the current "
        f"{RULE_LABELS[ss.rule]} schedule; select **GENERATE SCHEDULE** to apply the new inputs."
    )

if ss.get("dropped_unlocked"):
    st.warning(f"{ss.dropped_unlocked} unlocked manual edit(s) were discarded because the schedule was recalculated. Locked assignments were kept.")
    ss.dropped_unlocked = 0
has_draft = ss.draft is not None
sch = ss.draft if has_draft else plan["schedule"]
m = recompute_metrics(plan, sch) if has_draft else plan["metrics"]
uns, cal = plan["unscheduled"], plan["calendar"]
if has_draft:
    st.warning(f"Draft: {len(ss.draft_edits)} unsaved manual edit(s). KPIs and charts show the draft. Save changes or Revert changes below.")
if ss.rule == "WEIGHTED" and not has_draft and plan.get("optimization"):
    optimization = plan["optimization"]
    st.subheader("Generated weighted schedule")
    kpi_row([
        ("Solver status", optimization["status"]),
        ("Relative gap", f"{optimization['gap_percent']:.2f}%"
         if optimization["gap_percent"] is not None else "n/a"),
        ("Solve time", f"{optimization['solve_time_s']:.2f} s"),
    ])
    st.caption(
        "This is the generated machine schedule. Compare weighted objectives with "
        "dispatching rules on the Analysis & What-if page."
    )
total_ops = plan["ops"].drop_duplicates(["order_id", "op_seq"]).shape[0]
st.markdown(badge(ss.settings.calendar_label(), "warn" if ss.settings.is_continuous else "real"), unsafe_allow_html=True)
if not ss.settings.enforce_colour_limit:
    st.warning("Printer colour-capacity limit is off; confirm machine compatibility before publishing this schedule.")
for lk in plan.get("rejected_locks", []):
    st.error(f"Lock rejected for order {lk['order_id']} op {lk['op_seq']}: {lk['reason']}")

kpi_row([("Total operations", total_ops), ("Scheduled operations", len(sch)), ("Unscheduled operations", len(uns)),
         ("Makespan", fmt_duration(m["makespan_calendar_min"]), "Calendar time from first start to last completion"),
         ("Avg machine utilisation", f"{m['avg_utilisation']:.0%}", "Busy minutes / net available minutes over the schedule window")])
kpi_row([("Total tardiness", fmt_duration(m["total_tardiness_min"])), ("Tardy orders", m["tardy_orders"]),
         ("Operations past horizon", m["ops_beyond_horizon"], f"Horizon: {ss.settings.horizon_days} days"),
         ("Bottleneck machine", m["bottleneck_machine"] or "n/a"), ("Incomplete orders", m["incomplete_orders"])])

# ---- Gantt
names = ss.raw["machine"].set_index("Code")["Machine Name"].to_dict()
f1, f2 = st.columns(2)
machines = f1.multiselect("Filter machines", sorted(sch.machine_code.unique(), key=lambda x: int(x[1:])))
orders = f2.multiselect("Filter orders", sorted(sch.order_id.unique()))
g = sch.copy()
if machines: g = g[g.machine_code.isin(machines)]
if orders: g = g[g.order_id.isin(orders)]
if g.empty:
    st.info("No scheduled operations to display.")
else:
    pmap = ss.raw["process"].set_index("Code")["Process"].to_dict()
    g["Machine"] = g.machine_code.map(lambda c: f"{c} {names[c]}")
    g["Process"] = g.process_code.map(pmap)
    g["Order"] = g.order_id.astype(str)
    g["Duration (h)"] = (g.duration_min / 60).round(1)
    g["Priority"] = g.priority_level.fillna("Not established") if prio_ok else "Not established"
    hover = {"Order": True, "Process": True, "priority_raw": True, "Duration (h)": True, "start_time": "|%d %b %H:%M", "end_time": "|%d %b %H:%M", "Machine": False}
    if prio_ok:
        fig = px.timeline(g, x_start="start_time", x_end="end_time", y="Machine", color="Priority", color_discrete_map=PRIORITY_COLOURS,
                          category_orders={"Priority": PRIORITY_ORDER}, hover_data=hover)
    else:
        fig = px.timeline(g, x_start="start_time", x_end="end_time", y="Machine", color="Process", hover_data=hover)
    order = sorted(g.Machine.unique(), key=lambda s: int(s.split()[0][1:]))
    fig.update_yaxes(categoryorder="array", categoryarray=order[::-1], title=None)
    fig.update_layout(height=max(380, 34 * len(order) + 120), margin=dict(l=0, r=0, t=30, b=0), plot_bgcolor="#FFFFFF", paper_bgcolor="rgba(0,0,0,0)")
    fig.add_vline(x=pd.Timestamp(cal.plan_start) + pd.Timedelta(days=ss.settings.horizon_days), line_dash="dash", line_color="#D9534F",
                  annotation_text="Planning horizon end", annotation_position="top left")
    st.plotly_chart(fig, use_container_width=True)

# ---- supporting views
cap = m["capacity"].copy(); cap["Machine"] = cap.machine_code.map(lambda c: f"{c} {names[c]}")
t1, t2 = st.columns(2)
with t1:
    d = cap.assign(**{"Busy (h)": cap.busy_min_total / 60})
    st.plotly_chart(px.bar(d, x="Busy (h)", y="Machine", orientation="h", title="Machine workload (hours)", color_discrete_sequence=["#1769AA"])
                    .update_yaxes(autorange="reversed", title=None).update_layout(height=420, margin=dict(l=0, r=0, t=40, b=0)), use_container_width=True)
with t2:
    d = cap.assign(Utilisation=cap.utilisation_schedule_window * 100)
    st.plotly_chart(px.bar(d, x="Utilisation", y="Machine", orientation="h", title="Machine utilisation (% of net available time)", color_discrete_sequence=["#169B8C"])
                    .update_yaxes(autorange="reversed", title=None).update_layout(height=420, margin=dict(l=0, r=0, t=40, b=0)), use_container_width=True)

st.subheader("Machine capacity and status")
show = cap[["machine_code", "Machine", "nominal_available_min", "downtime_min", "net_available_min", "busy_min_total", "load_ratio", "status", "bottleneck"]].copy()
for c in ["nominal_available_min", "downtime_min", "net_available_min", "busy_min_total"]: show[c] = (show[c] / 60).round(1)
show.columns = ["Code", "Machine", "Nominal available (h)", "Downtime (h)", "Net available (h)", "Scheduled (h)", "Load ratio", "Status", "Bottleneck"]
st.dataframe(show.drop(columns="Code"), hide_index=True, use_container_width=True)

st.subheader("Operation sequence")
seq = sch.sort_values(["start_min", "machine_code"])[["order_id", "operation_id", "process_code", "machine_code", "start_time", "end_time", "duration_min", "priority_raw", "priority_level", "assignment_source", "status"]]
st.dataframe(seq, hide_index=True, use_container_width=True, height=300)

st.subheader("Unscheduled operations")
if uns.empty: st.success("All operations were scheduled.")
else: st.dataframe(uns, hide_index=True, use_container_width=True)

# ---- manual editing
st.subheader("Manual schedule editing")
pmap2 = ss.raw["process"].set_index("Code")["Process"].to_dict()
if ss.get("edit_msg"):
    getattr(st, ss.edit_msg[0])(ss.edit_msg[1]); ss.edit_msg = None
with st.container(border=True):
    st.caption("Change the machine or start time of one operation. Edits are validated against machine eligibility, colour capacity, precedence, release dates, overlaps, downtime and operating hours. A conflicting edit is rejected with the reason; nothing is shifted automatically.")
    oid = st.selectbox("Order", sorted(sch.order_id.unique()), key="ed_order")
    rows = sch[sch.order_id == oid].sort_values("op_seq")
    e1, e2 = st.columns(2)
    op_sel = e1.selectbox("Operation", rows.op_seq.tolist(), key=f"ed_op_{oid}",
                       format_func=lambda q: f"{q}: {pmap2[rows[rows.op_seq == q].process_code.iloc[0]]} on {rows[rows.op_seq == q].machine_code.iloc[0]}")
    cur = rows[rows.op_seq == op_sel].iloc[0]
    kid = f"{oid}_{op_sel}_{cur.machine_code}_{cur.start_min:.0f}"
    codes = list(names)
    machine = e2.selectbox("Machine", codes, index=codes.index(cur.machine_code), key=f"ed_m_{kid}", format_func=lambda c: f"{c} {names[c]}")
    d1, d2, d3 = st.columns(3)
    sd = d1.date_input("Start date", cur.start_time.date(), key=f"ed_d_{kid}")
    stt = d2.time_input("Start time", cur.start_time.time().replace(second=0, microsecond=0), key=f"ed_t_{kid}", step=300)
    lock = d3.checkbox("Lock this assignment (kept when the schedule is regenerated)", value=cur.assignment_source == "MANUAL_LOCKED", key=f"ed_l_{kid}")
    b1, b2, b3 = st.columns(3)
    if b1.button("Apply edit to draft", type="primary", use_container_width=True):
        ts = pd.Timestamp(datetime.combine(sd, stt))
        if abs((ts - cur.start_time).total_seconds()) < 60: ts = cur.start_time      # unchanged start: keep exact value
        reasons, prop = validate_edit(sch, plan["ops"], plan["orders"], cal, oid, int(op_sel), machine, ts, plan["downtime_op"], plan["unavailable"])
        if reasons:
            ss.edit_msg = ("error", "Edit rejected:\n\n" + "\n".join(f"- {r}" for r in reasons))
        else:
            new = apply_edit(sch, cal, prop, lock, plan["horizon_op"])
            bad = validate_schedule(new, plan["ops"], plan["orders"], cal, plan["unavailable"], plan["downtime_op"])
            if bad: ss.edit_msg = ("error", "Edit rejected (schedule would become inconsistent):\n\n" + "\n".join(f"- {r}" for r in bad))
            else:
                ss.draft = new; ss.draft_edits.append({**prop, "locked": lock})
                db.log_activity("Production Scheduling", "Manual edit (draft)", f"order {oid} op {op_sel} -> {machine} at {ts:%d %b %H:%M}")
                ss.edit_msg = ("success", f"Edit accepted into the draft: order {oid} operation {op_sel} on {machine}, {ts:%d %b %H:%M}.")
        st.rerun()
    if b2.button("Save changes", use_container_width=True, disabled=not has_draft):
        for ed in ss.draft_edits:
            if ed["locked"]: db.set_lock(ed["order_id"], ed["op_seq"], ed["machine_code"], cal.to_cal(ed["start_min"], "start"))
            else:
                db.clear_lock(ed["order_id"], ed["op_seq"]); ss.saved_unlocked += 1
        plan["schedule"] = ss.draft; plan["metrics"] = recompute_metrics(plan, ss.draft)
        db.save_schedule(ss.draft); mark_inputs_current(plan["inputs"].get("weights"))
        db.log_activity("Production Scheduling", "Manual edits saved", f"{len(ss.draft_edits)} edit(s)")
        ss.draft, ss.draft_edits = None, []
        ss.edit_msg = ("success", "Changes saved to the shared schedule. Locked assignments persist through regeneration; unlocked ones last until the next recalculation.")
        st.rerun()
    if b3.button("Revert changes", use_container_width=True, disabled=not has_draft):
        ss.draft, ss.draft_edits = None, []
        db.log_activity("Production Scheduling", "Manual edits reverted")
        ss.edit_msg = ("info", "Draft discarded; the saved schedule is shown."); st.rerun()

    st.markdown("**Assigned priority** (the original Prioritas value is never changed)")
    p1, p2, p3 = st.columns([1, 1, 2])
    orow = plan["orders"].set_index("order_id").loc[oid]
    newp = p1.selectbox("Assigned priority", [1, 2, 3, 4, 5], index=int(orow.priority_assigned) - 1, format_func=priority_label, key=f"ed_p_{oid}_{int(orow.priority_assigned)}")
    p2.metric("Original Prioritas", int(orow.priority_raw))
    if p3.button("Apply priority and reschedule", use_container_width=True):
        db.set_priority_override(oid, newp) if newp != int(orow.priority_raw) else db.clear_priority_override(oid)
        db.log_activity("Production Scheduling", "Order priority changed", f"order {oid}: {int(orow.priority_raw)} -> {newp}")
        ss.edit_msg = ("info", f"Priority of order {oid} set to {newp}. The schedule was recalculated; it only changes dispatch order under the Priority-Based rule."); st.rerun()

    lk = db.locks()
    if lk:
        st.markdown("**Locked assignments**")
        st.dataframe(pd.DataFrame(lk), hide_index=True, use_container_width=True)
        u1, u2 = st.columns([3, 1])
        sel = u1.selectbox("Unlock", [f"{x['order_id']}-{x['op_seq']}" for x in lk], key="unlock_sel")
        if u2.button("Unlock and recalculate"):
            a, b = sel.split("-"); db.clear_lock(int(a), int(b)); db.log_activity("Production Scheduling", "Lock removed", sel); st.rerun()

st.subheader("Export")
e1, e2, _ = st.columns([1, 1, 3])
e1.download_button("Download CSV", to_csv_bytes(seq), "schedule.csv", "text/csv")
e2.download_button("Download Excel", to_excel_bytes({"Schedule": seq, "Capacity": show, "Unscheduled": uns}), "schedule.xlsx")
