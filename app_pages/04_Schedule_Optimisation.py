import sys, pathlib, json
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from datetime import datetime, time
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from src import database as db
from src.state import init_state, ensure_plan, inputs_key
from src.ui_components import inject_css, page_header, kpi_row
from src.optimisation import run_rules, comparison_table, choose_best, OBJECTIVES
from src.resource_impact import impact_preview
from src.scheduling_rules import RULE_LABELS
from src.config import CAPACITY_PCT_RANGE, priority_label
from src.exports import to_csv_bytes, to_excel_bytes
from src.units import fmt_duration

init_state(); inject_css(); ss = st.session_state
page_header("Schedule Optimisation", "Compare dispatching rules, pick the best schedule found for an objective, and test what-if scenarios without touching live data.")
plan = ensure_plan()
raw, cal, S = ss.raw, plan["calendar"], ss.settings
H = S.operating_hours_per_day
names = raw["machine"].set_index("Code")["Machine Name"].to_dict()
RC = {"FCFS": "#748094", "SPT": "#1769AA", "EDD": "#169B8C", "PRIORITY": "#E9A23B"}

with st.container(border=True):
    st.markdown(f"**Current configuration** &nbsp; Active rule: **{RULE_LABELS[ss.rule]}** &nbsp;|&nbsp; Machine selection: {ss.objective} &nbsp;|&nbsp; Horizon: {S.horizon_days} d")
    st.caption(f"{S.calendar_label()}. Printer colour capacity {'enforced' if S.enforce_colour_limit else 'NOT enforced (relaxed sensitivity analysis)'}. "
               f"Priority convention: {S.priority_convention or 'not established'}.")

# =========================================================== rule comparison
st.subheader("Scenario comparison")
c1, c2 = st.columns([3, 1])
opt_keys = list(OBJECTIVES)
obj = c1.selectbox("Optimisation objective", opt_keys, format_func=OBJECTIVES.get, key="opt_obj")
if obj == "priority" and S.priority_convention is None:
    c1.caption("Needs a priority convention (Settings); the Priority-Based rule is also excluded until then.")
run = c2.button("Compare all rules", type="primary", use_container_width=True)
key_now = inputs_key(S, "ALL", ss.objective, None)
if run:
    with st.spinner("Running each dispatching rule..."):
        ss.opt_results = run_rules(raw, S, plan["inputs"], ss.objective); ss.opt_key = key_now
    db.log_activity("Schedule Optimisation", "Rules compared", ", ".join(ss.opt_results))
res = ss.get("opt_results")
if res and ss.get("opt_key") != key_now:
    st.warning("Inputs or settings changed since this comparison was run. Press Compare all rules to refresh it.")
if not res:
    st.info("Press Compare all rules to run every dispatching rule on the current orders, resources and settings. Each result is stored separately.")
else:
    tab = comparison_table(res)
    best, why = choose_best(tab, obj)
    if best: st.success(why)
    else: st.warning(why)
    show = tab.copy()
    for c in ("makespan_min", "total_tardiness_min", "high_priority_flow_min", "high_priority_tardiness_min"): show[c] = (show[c] / 1440).round(1)
    show["imbalance_std_min"] = (show.imbalance_std_min / 60).round(0)
    show[["avg_util", "max_util"]] = (show[["avg_util", "max_util"]] * 100).round(0)
    show.columns = ["Makespan (d)", "Avg util %", "Max util %", "Imbalance (std, h)", "Total tardiness (d)", "Tardy orders", "On-time orders", "Completed orders", "Incomplete orders",
                    "Unscheduled ops", "High-priority flow (d)", "High-priority tardiness (d)"]
    show.insert(0, "Best for objective", ["yes" if r == best else "" for r in show.index])
    st.dataframe(show, use_container_width=True)
    L = dict(height=330, margin=dict(l=0, r=0, t=40, b=0), plot_bgcolor="#FFFFFF")
    a, b = st.columns(2)
    a.plotly_chart(px.bar(tab.reset_index().assign(d=lambda x: x.makespan_min / 1440), x="rule", y="d", color="rule", color_discrete_map=RC, title="Makespan (days)", text_auto=".1f")
                   .update_layout(showlegend=False, yaxis_title=None, xaxis_title=None, **L), use_container_width=True)
    u = tab.reset_index().melt(id_vars="rule", value_vars=["avg_util", "max_util"], var_name="metric", value_name="v")
    u["metric"] = u.metric.map({"avg_util": "Average", "max_util": "Maximum"}); u["v"] *= 100
    b.plotly_chart(px.bar(u, x="rule", y="v", color="metric", barmode="group", title="Machine utilisation (%)", color_discrete_sequence=["#1769AA", "#E9A23B"])
                   .update_layout(yaxis_title=None, xaxis_title=None, legend_title=None, **L), use_container_width=True)
    w = pd.concat([p["metrics"]["capacity"].assign(rule=r)[["machine_code", "busy_min_total", "rule"]] for r, p in res.items()])
    w["h"] = w.busy_min_total / 60
    d, e = st.columns(2)
    d.plotly_chart(px.bar(w, x="machine_code", y="h", color="rule", barmode="group", title="Workload distribution (hours per machine)", color_discrete_map=RC)
                   .update_layout(yaxis_title=None, xaxis_title=None, legend_title=None, **{**L, "height": 360}), use_container_width=True)
    o = tab.reset_index()[["rule", "on_time_orders", "tardy_orders", "incomplete_orders"]].melt(id_vars="rule", var_name="state", value_name="n")
    o["state"] = o.state.map({"on_time_orders": "On time", "tardy_orders": "Delayed", "incomplete_orders": "Not fully scheduled"})
    e.plotly_chart(px.bar(o, x="rule", y="n", color="state", title="Order completion and tardiness (orders)", color_discrete_map={"On time": "#269B70", "Delayed": "#D9534F", "Not fully scheduled": "#748094"})
                   .update_layout(yaxis_title=None, xaxis_title=None, legend_title=None, **{**L, "height": 360}), use_container_width=True)
    x1, x2, x3, _ = st.columns([1, 1, 1.4, 2])
    x1.download_button("Comparison CSV", to_csv_bytes(show.reset_index()), "rule_comparison.csv", "text/csv")
    x2.download_button("Comparison Excel", to_excel_bytes({"Comparison": show.reset_index()}), "rule_comparison.xlsx")
    if best and best != ss.rule and x3.button(f"Use {best} as the active rule"):
        ss.rule = best; db.log_activity("Schedule Optimisation", "Active rule changed", best); st.rerun()

# =========================================================== what-if
st.subheader("What-if simulation")
st.caption(f"Runs the real scheduler under the **{ss.rule}** rule with one change applied and compares it with the current schedule. Nothing is written to the live data unless you save the scenario record.")
if ss.get("scen_msg"): getattr(st, ss.scen_msg[0])(ss.scen_msg[1]); ss.scen_msg = None
tA, tB, tC, tD = st.tabs(["A  Machine breakdown", "B  Urgent order", "C  Capacity change", "D  Priority change"])
change = None; kind = None
with tA:
    a1, a2, a3, a4 = st.columns(4)
    am = a1.selectbox("Machine", list(names), format_func=lambda c: f"{c} {names[c]}", key="sa_m")
    ad = a2.date_input("Start date", (cal.plan_start + pd.Timedelta(days=5)).date(), key="sa_d")
    at_ = a3.time_input("Start time", time(8, 0), key="sa_t", step=900)
    ah = a4.number_input("Downtime (hours)", 1.0, 24.0 * 120, 72.0, 1.0, key="sa_h")
    if st.button("Run scenario A", key="runA"):
        s0 = pd.Timestamp(datetime.combine(ad, at_)); change = {"type": "downtime", "machine": am, "start": s0, "end": s0 + pd.Timedelta(hours=ah), "reason": "What-if"}; kind = "A Machine breakdown"
with tB:
    b1, b2, b3 = st.columns(3)
    bp = b1.selectbox("Product", sorted(raw["product"]["No"]), index=11, key="sb_p")
    bq = b2.number_input("Quantity (m)", 1000.0, 5e6, 150000.0, 1000.0, key="sb_q")
    bpri = b3.selectbox("Priority", [1, 2, 3, 4, 5], index=4, key="sb_pri", format_func=priority_label)
    b4, b5 = st.columns(2)
    br = b4.date_input("Release", (cal.plan_start + pd.Timedelta(days=5)).date(), key="sb_r"); bd = b5.date_input("Due", (cal.plan_start + pd.Timedelta(days=12)).date(), key="sb_d")
    if st.button("Run scenario B", key="runB"):
        if pd.Timestamp(bd) <= pd.Timestamp(br) or pd.Timestamp(br) < cal.plan_start: st.error("Due must be after release, and release cannot precede the planning start.")
        else: change = {"type": "urgent_order", "product_id": int(bp), "running_meter": bq, "priority": int(bpri), "release": pd.Timestamp(br), "due": pd.Timestamp(bd)}; kind = "B Urgent order"
with tC:
    c1_, c2_, c3_ = st.columns(3)
    cm = c1_.selectbox("Machine", list(names), format_func=lambda c: f"{c} {names[c]}", key="sc_m")
    ch_ = c2_.number_input(f"Working hours/day (plant: {H:g})", 1.0, float(H), float(H), 0.5, key="sc_h")
    cp_ = c3_.slider("Capacity %", CAPACITY_PCT_RANGE[0], CAPACITY_PCT_RANGE[1], 100, key="sc_p")
    st.caption("Demonstration adjustment: lowers or raises the machine's throughput. Not factory data.")
    if st.button("Run scenario C", key="runC"): change = {"type": "capacity", "machine": cm, "hours": ch_, "pct": cp_}; kind = "C Capacity change"
with tD:
    d1_, d2_ = st.columns(2)
    do = d1_.selectbox("Order", plan["orders"].order_id.tolist(), key="sd_o")
    cur_p = int(plan["orders"].set_index("order_id").loc[do, "priority_assigned"])
    dp = d2_.selectbox(f"New priority (currently {priority_label(cur_p)})", [1, 2, 3, 4, 5], index=cur_p - 1, key=f"sd_p_{do}", format_func=priority_label)
    if ss.rule != "PRIORITY": st.info(f"The {ss.rule} rule does not use priority, so this scenario is expected to change nothing. Switch the active rule to Priority-Based to see an effect.")
    if st.button("Run scenario D", key="runD"): change = {"type": "priority", "order_id": int(do), "priority": int(dp)}; kind = "D Priority change"

if change:
    with st.spinner("Rescheduling with the scenario applied..."):
        ss.scenario = impact_preview(raw, S, plan, change, ss.rule, ss.objective); ss.scenario_kind = kind

sc = ss.get("scenario")
if sc:
    sm = sc["summary"]; ch = sc["change"]
    with st.container(border=True):
        st.markdown(f"**Scenario {ss.scenario_kind}: original vs new schedule** (preview only)")
        kpi_row([("Makespan", fmt_duration(sm["makespan_after"]), f"{fmt_duration(sm['makespan_after'] - sm['makespan_before'])} (was {fmt_duration(sm['makespan_before'])})"),
                 ("Total tardiness", fmt_duration(sm["tardiness_after"]), f"{fmt_duration(sm['tardiness_after'] - sm['tardiness_before'])}"),
                 ("Tardy orders", sm["tardy_after"], f"{sm['tardy_after'] - sm['tardy_before']:+d}"),
                 ("Unscheduled operations", sm["unscheduled_after"], f"{sm['unscheduled_after'] - sm['unscheduled_before']:+d}"),
                 ("Avg utilisation", f"{sm['util_after']:.0%}", f"{(sm['util_after'] - sm['util_before']) * 100:+.1f} pts")])
        kpi_row([("Operations changed", sm["ops_changed"]), ("Orders affected", sm["orders_affected"]), ("Machines affected", ", ".join(sm["machines_affected"]) or "none"),
                 ("Bottleneck", sm["bottleneck_after"] or "n/a", f"was {sm['bottleneck_before']}")])
        wl = pd.DataFrame({"machine": list(sm["busy_before"]), "Original": [v / 60 for v in sm["busy_before"].values()], "Scenario": [sm["busy_after"][k] / 60 for k in sm["busy_before"]]})
        st.plotly_chart(px.bar(wl.melt("machine", var_name="schedule", value_name="h"), x="machine", y="h", color="schedule", barmode="group", title="Workload change (hours per machine)",
                               color_discrete_map={"Original": "#748094", "Scenario": "#1769AA"}).update_layout(height=320, margin=dict(l=0, r=0, t=40, b=0), yaxis_title=None, xaxis_title=None, legend_title=None), use_container_width=True)
        if ch["type"] == "priority" and not sm["rule_uses_priority"] and sm["ops_changed"] == 0:
            st.info(f"No operation moved: the {ss.rule} rule does not use priority.")
        if not sc["unscheduled"].empty:
            st.error(f"{len(sc['unscheduled'])} operation(s) cannot be scheduled in the scenario:"); st.dataframe(sc["unscheduled"], hide_index=True, use_container_width=True, height=180)
        for lk in sc["rejected_locks"]: st.warning(f"Locked assignment order {lk['order_id']} op {lk['op_seq']} would be dropped: {lk['reason']}.")
        if len(sc["table"]): st.dataframe(sc["table"].drop(columns="operation_id"), hide_index=True, use_container_width=True, height=260)
        n1, n2, n3 = st.columns([2, 1, 1])
        sname = n1.text_input("Scenario name", f"{ss.scenario_kind}", key="scen_name")
        if n2.button("Save scenario", use_container_width=True):
            params = {k: (v.isoformat() if isinstance(v, pd.Timestamp) else v) for k, v in ch.items()}
            db.save_scenario(sname, ss.scenario_kind, params, ss.rule, ss.objective,
                             {k: v for k, v in sm.items() if k not in ("busy_before", "busy_after")})
            db.log_activity("Schedule Optimisation", "Scenario saved", sname); ss.scen_msg = ("success", f"Scenario saved as '{sname}'. Live data was not changed."); st.rerun()
        if n3.button("Reset scenario", use_container_width=True):
            ss.scenario = None; st.rerun()

saved = db.scenarios()
if len(saved):
    st.subheader("Saved scenarios")
    view = saved.assign(summary=saved.summary.map(lambda s: (lambda d: f"makespan {fmt_duration(d.get('makespan_after', float('nan')))}, tardiness {fmt_duration(d.get('tardiness_after', float('nan')))}, unscheduled {d.get('unscheduled_after')}")(json.loads(s))))
    st.dataframe(view[["id", "name", "rule", "created", "summary"]], hide_index=True, use_container_width=True)
    s1, s2, s3 = st.columns([2, 1, 1])
    pick = s1.selectbox("Saved scenario", saved.id.tolist(), format_func=lambda i: saved.set_index("id").loc[i, "name"], key="saved_pick")
    if s2.button("Re-run on current data"):
        row = saved.set_index("id").loc[pick]; p = json.loads(row.params)
        for k in ("start", "end", "release", "due"):
            if k in p: p[k] = pd.Timestamp(p[k])
        p.pop("new_order_id", None)
        ss.scenario = impact_preview(raw, S, plan, p, ss.rule, ss.objective); ss.scenario_kind = row.kind; st.rerun()
    if s3.button("Delete saved"): db.delete_scenario(pick); st.rerun()
