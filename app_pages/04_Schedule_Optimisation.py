import sys, pathlib, json
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from datetime import datetime, time
import pandas as pd
import plotly.express as px
import streamlit as st
from src import database as db
from src.state import init_state, ensure_plan, inputs_key
from src.ui_components import inject_css, page_header, kpi_row
from src.optimisation import (
    choose_best, comparison_table, run_rules,
)
from src.scheduling.cpsat_optimizer import (
    OBJECTIVE_LABELS, OBJECTIVE_ORDER, OBJECTIVE_PRESETS, optimise,
)
from src.resource_impact import impact_preview
from src.scheduling_rules import RULES, RULE_LABELS
from src.config import CAPACITY_PCT_RANGE, priority_label
from src.schedule_validation import validate_schedule
from src.exports import to_csv_bytes, to_excel_bytes
from src.planning import run_plan
from src.units import fmt_duration

init_state(); inject_css(); ss = st.session_state
page_header(
    "Schedule Analysis & What-if",
    "Compare dispatching heuristics with weighted CP-SAT and preview operational scenarios. "
    "This page does not activate or display a new machine schedule.",
)
plan = ensure_plan()
raw, cal, S = ss.raw, plan["calendar"], ss.settings
H = S.operating_hours_per_day
names = raw["machine"].set_index("Code")["Machine Name"].to_dict()
RC = {"FCFS": "#748094", "SPT": "#1769AA", "EDD": "#169B8C", "PRIORITY": "#E9A23B"}
RC["WEIGHTED"] = "#7C5CE7"
ANALYSIS_TARGETS = {
    "Weighted objective (CP-SAT)": None,
    "Minimise makespan": ("makespan", "FCFS"),
    "Minimise mean flow time": ("mean_flow", "SPT"),
    "Minimise total tardiness": ("tardiness", "EDD"),
    "Minimise priority-weighted flow time": ("priority_flow", "PRIORITY"),
}


def _apply_whatif_preset():
    selected = st.session_state.whatif_preset_input
    for key, value in OBJECTIVE_PRESETS[selected].items():
        st.session_state[f"whatif_weight_{key}"] = value


def _completed_flow_minutes(candidate):
    completion = candidate["metrics"]["order_completion"].set_index("order_id")
    completed = completion[completion["complete"]]
    if completed.empty:
        return pd.Series(dtype=float)
    releases = candidate["orders"].set_index("order_id").loc[
        completed.index, "release_date",
    ]
    return (
        pd.to_datetime(completed["completion_time"]) - pd.to_datetime(releases)
    ).dt.total_seconds() / 60


def _mean_flow_time_minutes(candidate):
    flow = _completed_flow_minutes(candidate)
    return float(flow.mean()) if not flow.empty else float("nan")


def _priority_weighted_flow_minutes(candidate):
    flow = _completed_flow_minutes(candidate)
    if flow.empty:
        return float("nan")
    priorities = candidate["orders"].set_index("order_id").loc[
        flow.index, "priority_assigned",
    ]
    return float((flow * priorities).sum())


if "whatif_preset_input" not in ss:
    ss.whatif_preset_input = "Balanced"
for _key in OBJECTIVE_ORDER:
    if f"whatif_weight_{_key}" not in ss:
        ss[f"whatif_weight_{_key}"] = ss.objective_weights.get(
            _key, OBJECTIVE_PRESETS["Balanced"][_key],
        )


def _run_what_if(change, rule, objective, weights, time_limit_s, progress_callback=None):
    base_plan = plan
    total_weight = sum(float(value) for value in weights.values())
    weighted_inputs = {
        key: float(value) / total_weight
        for key, value in weights.items() if value > 0
    } if total_weight else {}
    existing = plan.get("optimization") or {}
    if rule == "WEIGHTED":
        baseline_ready = (
            plan.get("meta", {}).get("rule") == "WEIGHTED"
            and existing.get("objective_weights") == weighted_inputs
            and abs(existing.get("time_limit_s", 0) - time_limit_s) < 1e-9
        )
    else:
        baseline_ready = plan.get("meta", {}).get("rule") == rule
    offset = 0.0
    if not baseline_ready:
        if rule == "WEIGHTED":
            def baseline_progress(fraction, message):
                if progress_callback:
                    progress_callback(fraction * 0.5, f"Baseline: {message}")

            base_plan = run_plan(
                raw, S, rule="FCFS", **plan["inputs"],
            )
            base_plan["inputs"] = plan["inputs"]
            base_plan = optimise(
                base_plan, weights, time_limit_s=time_limit_s,
                warm_start=plan, progress_callback=baseline_progress,
            )
            offset = 0.5
        else:
            base_plan = run_plan(
                raw, S, rule=rule, objective=objective, **plan["inputs"],
            )
            base_plan["inputs"] = plan["inputs"]

    def scenario_progress(fraction, message):
        if progress_callback:
            progress_callback(offset + (1 - offset) * fraction, f"Scenario: {message}")

    return impact_preview(
        raw, S, base_plan, change, rule, objective, weights,
        progress_callback=scenario_progress if rule == "WEIGHTED" else None,
        time_limit_s=time_limit_s,
    )

with st.container(border=True):
    st.markdown(
        f"**Active schedule:** {RULE_LABELS[ss.rule]} &nbsp;|&nbsp; "
        f"**Machine selection:** {ss.objective} &nbsp;|&nbsp; "
        f"**Horizon:** {S.horizon_days} d"
    )
    st.caption(
        f"Calendar: {S.operating_hours_per_day:g} h/day, "
        f"{S.operating_days_per_week} days/week. Printer colour limit: "
        f"{'on' if S.enforce_colour_limit else 'off'}."
    )

# =========================================================== schedule comparisons
st.subheader("Compare scheduling methods")
st.caption(
    "Compare dispatching heuristics, or include a weighted CP-SAT analysis. "
    "Analysis reports feasibility and performance only; it does not change the active schedule."
)
analysis_target = st.selectbox(
    "Analysis objective",
    list(ANALYSIS_TARGETS),
    key="analysis_objective_input",
)
target_details = ANALYSIS_TARGETS[analysis_target]
include_weighted = target_details is None
compare_metric = "makespan" if include_weighted else target_details[0]
selected_rule = None if include_weighted else target_details[1]
priority_unavailable = selected_rule == "PRIORITY" and S.priority_convention is None
if priority_unavailable:
    st.caption("Set a priority convention in Settings before comparing the Priority-based method.")

analysis_weights = {
    key: float(ss[f"whatif_weight_{key}"])
    for key in OBJECTIVE_ORDER
}
analysis_time_limit = float(ss.get("analysis_time_limit_input", 30))
analysis_gap = float(ss.get("analysis_gap_input", 0.01))
if include_weighted:
    with st.container(border=True):
        st.markdown("**Weighted objective options**")
        st.selectbox(
            "Objective preset", list(OBJECTIVE_PRESETS), key="whatif_preset_input",
            on_change=_apply_whatif_preset,
        )
        for row_start in (0, 3):
            cols = st.columns(3)
            for index, key in enumerate(OBJECTIVE_ORDER[row_start:row_start + 3]):
                analysis_weights[key] = cols[index].slider(
                    f"{OBJECTIVE_LABELS[key]} weight", 0.0, 1.0,
                    key=f"whatif_weight_{key}",
                    help="Weights are relative; their ratios determine the trade-off.",
                )
        solve_cols = st.columns(2)
        analysis_time_limit = solve_cols[0].slider(
            "Solve time limit (seconds)", 5, 120, 30, 5,
            key="analysis_time_limit_input",
        )
        analysis_gap = solve_cols[1].slider(
            "Relative gap limit", 0.0, 0.10, 0.01, 0.005,
            key="analysis_gap_input",
        )
run = st.button(
    "Compare methods", type="primary", use_container_width=True,
    disabled=priority_unavailable or (include_weighted and not any(analysis_weights.values())),
    key="run_schedule_comparison",
)
analysis_key = inputs_key(
    S, "ALL", analysis_target,
    {
        "weights": analysis_weights if include_weighted else None,
        "time_limit_s": analysis_time_limit if include_weighted else None,
        "gap": analysis_gap if include_weighted else None,
    },
)
key_now = analysis_key
if run:
    with st.spinner("Generating dispatch-rule comparison schedules..."):
        results = run_rules(raw, S, plan["inputs"], "makespan")
    ss.opt_cpsat_result = None
    if include_weighted:
        progress = st.progress(0.0, text="Solving the weighted comparison")
        try:
            candidate = optimise(
                plan, analysis_weights, time_limit_s=analysis_time_limit,
                gap=analysis_gap, warm_start=plan,
                progress_callback=lambda fraction, message: progress.progress(
                    fraction, text=message,
                ),
            )
        except ValueError as exc:
            st.error(f"Could not analyse the weighted objective: {exc}")
        else:
            violations = validate_schedule(
                candidate["schedule"], candidate["ops"], candidate["orders"],
                candidate["calendar"], candidate["unavailable"], candidate["downtime_op"],
            )
            if candidate["status"] == "INFEASIBLE":
                st.error("CP-SAT proved the weighted model infeasible.")
            elif violations:
                st.error("The weighted candidate failed schedule validation: " + "; ".join(violations))
            else:
                results["WEIGHTED"] = candidate
                ss.opt_cpsat_result = candidate["optimization"]
                db.log_activity(
                    "Schedule Optimisation", "Weighted methods compared",
                    candidate["status"],
                )
    ss.opt_results = results
    ss.opt_key = key_now
    db.log_activity("Schedule Analysis", "Schedules compared", ", ".join(results))

res = ss.get("opt_results")
if res and ss.get("opt_key") != key_now:
    st.warning("Comparison settings or planning inputs changed. Run the comparison again to refresh it.")
if res and ss.get("opt_key") == key_now and ss.get("opt_cpsat_result"):
    opt = ss.opt_cpsat_result
    weighted_plan = res.get("WEIGHTED")
    st.markdown("**Weighted CP-SAT feasibility**")
    kpi_row([
        ("Solver status", opt["status"]),
        ("Constraint validation", "Passed" if weighted_plan else "Not passed"),
        ("Unscheduled operations", len(weighted_plan["unscheduled"]) if weighted_plan else "n/a"),
        ("Gap", f"{opt['gap_percent']:.2f}%" if opt["gap_percent"] is not None else "n/a"),
        ("Solve time", f"{opt['solve_time_s']:.2f} s"),
    ])
    if opt["fallback_used"]:
        st.info("CP-SAT did not improve the feasible heuristic result within the time limit.")
if not res:
    st.info("Run a comparison to see how the scheduling methods perform on the current orders, resources, and settings.")
else:
    tab = comparison_table(res)
    tab["priority_weighted_flow_min"] = {
        method: _priority_weighted_flow_minutes(candidate)
        for method, candidate in res.items()
    }
    tab["mean_flow_min"] = {
        method: _mean_flow_time_minutes(candidate)
        for method, candidate in res.items()
    }
    opt = (
        ss.get("opt_cpsat_result")
        if include_weighted and ss.get("opt_key") == key_now else None
    )
    if opt:
        weighted_scores = {
            **opt["heuristic_scores"],
            "WEIGHTED": opt["weighted_score"],
        }
        tab["weighted_score"] = tab.index.map(weighted_scores)
        ranked = tab.assign(
            _weighted_score=tab.weighted_score.fillna(float("inf")),
        ).sort_values(
            ["unscheduled_ops", "_weighted_score", "total_tardiness_min", "makespan_min"],
        )
        best = ranked.index[0]
        why = (
            f"{'Weighted CP-SAT' if best == 'WEIGHTED' else best} has the best "
            f"normalised weighted score ({weighted_scores.get(best, float('nan')):.4f}) "
            "among the compared methods."
        )
    elif compare_metric == "mean_flow":
        ranked = tab.assign(
            _mean_flow=tab.mean_flow_min.fillna(float("inf")),
        ).sort_values(
            ["unscheduled_ops", "_mean_flow", "total_tardiness_min", "makespan_min"],
        )
        best = ranked.index[0]
        why = (
            f"{RULE_LABELS.get(best, best)} has the lowest mean flow time "
            "among the compared methods."
        )
    elif compare_metric == "priority_flow":
        ranked = tab.assign(
            _priority_flow=tab.priority_weighted_flow_min.fillna(float("inf")),
        ).sort_values(
            ["unscheduled_ops", "_priority_flow", "total_tardiness_min", "makespan_min"],
        )
        best = ranked.index[0]
        why = (
            f"{RULE_LABELS.get(best, best)} has the lowest priority-weighted flow time "
            "among the compared methods."
        )
    else:
        best, why = choose_best(tab, compare_metric)
    (st.success if best else st.warning)(why)
    show = tab.copy()
    for c in (
        "makespan_min", "total_tardiness_min", "high_priority_flow_min",
        "high_priority_tardiness_min", "priority_weighted_flow_min",
    ):
        show[c] = (show[c] / 1440).round(1)
    show["mean_flow_min"] = (show["mean_flow_min"] / 1440).round(1)
    show["imbalance_std_min"] = (show.imbalance_std_min / 60).round(0)
    show[["avg_util", "max_util"]] = (show[["avg_util", "max_util"]] * 100).round(0)
    show.columns = [
        "Makespan (d)", "Avg util %", "Max util %", "Imbalance (std, h)", "Total tardiness (d)",
        "Tardy orders", "On-time orders", "Completed orders", "Incomplete orders", "Unscheduled ops",
        "High-priority flow (d)", "High-priority tardiness (d)", "Priority-weighted flow (weighted d)",
        "Mean flow (d)",
    ] + (["Weighted score"] if "weighted_score" in show.columns else [])
    show.index = show.index.map(
        lambda name: "Weighted CP-SAT" if name == "WEIGHTED" else name,
    )
    show.insert(0, "Recommended candidate", ["yes" if r == best else "" for r in tab.index])
    st.dataframe(show, use_container_width=True)
    if not include_weighted:
        st.caption(
            f"Ranking by the selected KPI; its associated dispatching rule is "
            f"{RULE_LABELS.get(selected_rule, selected_rule)}."
        )
    if best == "WEIGHTED" and include_weighted and ss.get("opt_key") == key_now:
        st.info(
            "Weighted CP-SAT has the lowest normalised score for these six weights. "
            "To generate its machine schedule, choose Weighted Objectives on the Schedule page."
        )
    L = dict(height=330, margin=dict(l=0, r=0, t=40, b=0), plot_bgcolor="#FFFFFF")
    a, b = st.columns(2)
    a.plotly_chart(
        px.bar(tab.reset_index().assign(d=lambda x: x.makespan_min / 1440), x="rule", y="d", color="rule",
               color_discrete_map=RC, title="Makespan (days)", text_auto=".1f")
        .update_layout(showlegend=False, yaxis_title=None, xaxis_title=None, **L),
        use_container_width=True,
    )
    u = tab.reset_index().melt(id_vars="rule", value_vars=["avg_util", "max_util"], var_name="metric", value_name="v")
    u["metric"] = u.metric.map({"avg_util": "Average", "max_util": "Maximum"}); u["v"] *= 100
    b.plotly_chart(
        px.bar(u, x="rule", y="v", color="metric", barmode="group", title="Machine utilisation (%)",
               color_discrete_sequence=["#1769AA", "#E9A23B"])
        .update_layout(yaxis_title=None, xaxis_title=None, legend_title=None, **L),
        use_container_width=True,
    )
    w = pd.concat([p["metrics"]["capacity"].assign(rule=r)[["machine_code", "busy_min_total", "rule"]] for r, p in res.items()])
    w["h"] = w.busy_min_total / 60
    d, e = st.columns(2)
    d.plotly_chart(
        px.bar(w, x="machine_code", y="h", color="rule", barmode="group",
               title="Workload distribution (hours per machine)", color_discrete_map=RC)
        .update_layout(yaxis_title=None, xaxis_title=None, legend_title=None, **{**L, "height": 360}),
        use_container_width=True,
    )
    o = tab.reset_index()[["rule", "on_time_orders", "tardy_orders", "incomplete_orders"]].melt(
        id_vars="rule", var_name="state", value_name="n"
    )
    o["state"] = o.state.map({
        "on_time_orders": "On time", "tardy_orders": "Delayed", "incomplete_orders": "Not fully scheduled"
    })
    e.plotly_chart(
        px.bar(o, x="rule", y="n", color="state", title="Order completion and tardiness (orders)",
               color_discrete_map={"On time": "#269B70", "Delayed": "#D9534F", "Not fully scheduled": "#748094"})
        .update_layout(yaxis_title=None, xaxis_title=None, legend_title=None, **{**L, "height": 360}),
        use_container_width=True,
    )
    x1, x2, x3, _ = st.columns([1, 1, 1.4, 2])
    x1.download_button("Comparison CSV", to_csv_bytes(show.reset_index()), "rule_comparison.csv", "text/csv")
    x2.download_button("Comparison Excel", to_excel_bytes({"Comparison": show.reset_index()}), "rule_comparison.xlsx")
    if best and best != "WEIGHTED" and best != ss.rule and x3.button(f"Use {best} as the active rule"):
        ss.rule = best; db.log_activity("Schedule Analysis", "Active rule changed", best); st.rerun()

# =========================================================== operational what-if
st.subheader("Operational what-if scenarios")
st.caption("Choose a scheduling method, then preview how a breakdown, urgent order, capacity or priority change affects its schedule.")
if ss.get("scen_msg"): getattr(st, ss.scen_msg[0])(ss.scen_msg[1]); ss.scen_msg = None
scenario_rules = [rule for rule in RULES if rule != "PRIORITY" or S.priority_convention is not None]
scenario_rules.append("WEIGHTED")
scenario_default = ss.rule if ss.rule in scenario_rules else scenario_rules[0]
scenario_rule = st.selectbox(
    "Scenario scheduling method", scenario_rules,
    index=scenario_rules.index(scenario_default),
    format_func=RULE_LABELS.get, key="whatif_rule",
)
scenario_weights = analysis_weights
scenario_time_limit = analysis_time_limit
weighted_weights_valid = any(value > 0 for value in scenario_weights.values())
if scenario_rule == "WEIGHTED":
    weight_summary = ", ".join(
        f"{OBJECTIVE_LABELS[key]} {scenario_weights[key]:.0%}"
        for key in OBJECTIVE_ORDER
    )
    st.caption(
        f"Uses the weighted objective settings from Compare scheduling methods: {weight_summary}; "
        f"{scenario_time_limit:g} second time limit. "
        "Search runs only when you select a Run scenario button."
    )
    if not include_weighted:
        st.info(
            "To view or change these weights, select **Dispatching rules + weighted CP-SAT** "
            "under Compare scheduling methods above."
        )
    if not weighted_weights_valid:
        st.warning("Set at least one weighted objective above zero before running this scenario.")
tA, tB, tC, tD = st.tabs(["A  Machine breakdown", "B  Urgent order", "C  Capacity change", "D  Priority change"])
change = None; kind = None
with tA:
    a1, a2, a3, a4 = st.columns(4)
    am = a1.selectbox("Machine", list(names), format_func=lambda c: f"{c} {names[c]}", key="sa_m")
    ad = a2.date_input("Start date", (cal.plan_start + pd.Timedelta(days=5)).date(), key="sa_d")
    at_ = a3.time_input("Start time", time(8, 0), key="sa_t", step=900)
    ah = a4.number_input("Downtime (hours)", 1.0, 24.0 * 120, 72.0, 1.0, key="sa_h")
    if st.button("Run scenario A", key="runA", disabled=scenario_rule == "WEIGHTED" and not weighted_weights_valid):
        s0 = pd.Timestamp(datetime.combine(ad, at_)); change = {"type": "downtime", "machine": am, "start": s0, "end": s0 + pd.Timedelta(hours=ah), "reason": "What-if"}; kind = "A Machine breakdown"
with tB:
    b1, b2, b3 = st.columns(3)
    bp = b1.selectbox("Product", sorted(raw["product"]["No"]), index=11, key="sb_p")
    bq = b2.number_input("Quantity (m)", 1000.0, 5e6, 150000.0, 1000.0, key="sb_q")
    bpri = b3.selectbox("Priority", [1, 2, 3, 4, 5], index=4, key="sb_pri", format_func=priority_label)
    b4, b5 = st.columns(2)
    br = b4.date_input("Release", (cal.plan_start + pd.Timedelta(days=5)).date(), key="sb_r"); bd = b5.date_input("Due", (cal.plan_start + pd.Timedelta(days=12)).date(), key="sb_d")
    if st.button("Run scenario B", key="runB", disabled=scenario_rule == "WEIGHTED" and not weighted_weights_valid):
        if pd.Timestamp(bd) <= pd.Timestamp(br) or pd.Timestamp(br) < cal.plan_start: st.error("Due must be after release, and release cannot precede the planning start.")
        else: change = {"type": "urgent_order", "product_id": int(bp), "running_meter": bq, "priority": int(bpri), "release": pd.Timestamp(br), "due": pd.Timestamp(bd)}; kind = "B Urgent order"
with tC:
    c1_, c2_, c3_ = st.columns(3)
    cm = c1_.selectbox("Machine", list(names), format_func=lambda c: f"{c} {names[c]}", key="sc_m")
    ch_ = c2_.number_input(f"Working hours/day (plant: {H:g})", 1.0, float(H), float(H), 0.5, key="sc_h")
    cp_ = c3_.slider("Capacity adjustment (%)", CAPACITY_PCT_RANGE[0], CAPACITY_PCT_RANGE[1], 100, key="sc_p")
    if st.button("Run scenario C", key="runC", disabled=scenario_rule == "WEIGHTED" and not weighted_weights_valid): change = {"type": "capacity", "machine": cm, "hours": ch_, "pct": cp_}; kind = "C Capacity change"
with tD:
    d1_, d2_ = st.columns(2)
    do = d1_.selectbox("Order", plan["orders"].order_id.tolist(), key="sd_o")
    cur_p = int(plan["orders"].set_index("order_id").loc[do, "priority_assigned"])
    dp = d2_.selectbox(f"New priority (currently {priority_label(cur_p)})", [1, 2, 3, 4, 5], index=cur_p - 1, key=f"sd_p_{do}", format_func=priority_label)
    if scenario_rule != "PRIORITY": st.info(f"{RULE_LABELS[scenario_rule]} does not dispatch by priority, so this scenario may not change the schedule. Select Priority-Based to isolate the priority effect.")
    if st.button("Run scenario D", key="runD", disabled=scenario_rule == "WEIGHTED" and not weighted_weights_valid): change = {"type": "priority", "order_id": int(do), "priority": int(dp)}; kind = "D Priority change"

if change:
    if scenario_rule == "WEIGHTED":
        weighted_progress = st.progress(0.0, text="Preparing weighted what-if schedules")
        ss.scenario = _run_what_if(
            change, scenario_rule, ss.objective, scenario_weights, scenario_time_limit,
            progress_callback=lambda fraction, message: weighted_progress.progress(
                fraction, text=message,
            ),
        )
    else:
        with st.spinner("Rescheduling with the scenario applied..."):
            ss.scenario = _run_what_if(
                change, scenario_rule, ss.objective, scenario_weights, scenario_time_limit,
            )
    ss.scenario_kind = kind
    ss.scenario_rule = scenario_rule
    ss.scenario_objective_weights = scenario_weights
    ss.scenario_time_limit = scenario_time_limit

sc = ss.get("scenario")
if sc:
    sm = sc["summary"]; ch = sc["change"]
    with st.container(border=True):
        st.markdown(
            f"**Scenario {ss.scenario_kind} with "
            f"{RULE_LABELS[ss.get('scenario_rule', ss.rule)]}: original vs new schedule** "
            "(preview only)"
        )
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
            st.info(f"No operation moved: the {RULE_LABELS[ss.get('scenario_rule', ss.rule)]} rule does not use priority.")
        if not sc["unscheduled"].empty:
            st.error(f"{len(sc['unscheduled'])} operation(s) cannot be scheduled in the scenario:"); st.dataframe(sc["unscheduled"], hide_index=True, use_container_width=True, height=180)
        for lk in sc["rejected_locks"]: st.warning(f"Locked assignment order {lk['order_id']} op {lk['op_seq']} would be dropped: {lk['reason']}.")
        if len(sc["table"]): st.dataframe(sc["table"].drop(columns="operation_id"), hide_index=True, use_container_width=True, height=260)
        n1, n2, n3 = st.columns([2, 1, 1])
        sname = n1.text_input("Scenario name", f"{ss.scenario_kind}", key="scen_name")
        if n2.button("Save scenario", use_container_width=True):
            params = {k: (v.isoformat() if isinstance(v, pd.Timestamp) else v) for k, v in ch.items()}
            scenario_rule_used = ss.get("scenario_rule", ss.rule)
            if scenario_rule_used == "WEIGHTED":
                params["objective_weights"] = ss.get("scenario_objective_weights", scenario_weights)
                params["weighted_time_limit_s"] = ss.get("scenario_time_limit", scenario_time_limit)
            db.save_scenario(sname, ss.scenario_kind, params, scenario_rule_used, ss.objective,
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
        objective_weights = p.pop(
            "objective_weights", ss.get("objective_weights", OBJECTIVE_PRESETS["Balanced"]),
        )
        if "setup" not in objective_weights:
            objective_weights = {
                "tardiness": float(objective_weights.get("tardiness", 0.30)),
                "priority": float(objective_weights.get("priority", 0.15)),
                "setup": 0.0,
                "makespan": float(objective_weights.get("makespan", 0.15)),
                "imbalance": float(objective_weights.get("balance", 0.10)),
                "stability": 0.0,
            }
        old_iterations = p.pop("weighted_iterations", None)
        scenario_time_limit = p.pop(
            "weighted_time_limit_s",
            max(5, min(120, old_iterations // 5)) if old_iterations else 30,
        )
        if row.rule == "WEIGHTED":
            weighted_progress = st.progress(0.0, text="Preparing weighted what-if schedules")
            ss.scenario = _run_what_if(
                p, row.rule, row.objective, objective_weights, scenario_time_limit,
                progress_callback=lambda fraction, message: weighted_progress.progress(
                    fraction, text=message,
                ),
            )
        else:
            with st.spinner("Rescheduling with the saved scenario..."):
                ss.scenario = _run_what_if(
                    p, row.rule, row.objective, objective_weights, scenario_time_limit,
                )
        ss.scenario_kind = row.kind
        ss.scenario_rule = row.rule
        ss.scenario_objective_weights = objective_weights
        ss.scenario_time_limit = scenario_time_limit
        st.rerun()
    if s3.button("Delete saved"): db.delete_scenario(pick); st.rerun()
