"""Printer colour-capacity analysis and ON vs OFF comparison. Nothing here relaxes capacity or adds machines."""
from dataclasses import replace
from .preprocessing import build_all
from .planning import run_plan

OFF_LABEL = "RELAXED-CONSTRAINT SENSITIVITY ANALYSIS - not a verified feasible production plan"
ON_LABEL = "Constraint ON (assumption: printer Color >= product colours; needs validation)"


def capacity_report(raw, settings):
    """Demand versus calendar capacity for machines forced by the colour constraint (ON)."""
    s_on = replace(settings, enforce_colour_limit=True)
    plan = run_plan(raw, s_on, rule="FCFS")
    ops, cal = plan["ops"], plan["calendar"]
    nominal = cal.nominal_available_minutes(settings.horizon_days)
    printing = ops[ops.process_code == "P1"]
    feas = printing[printing.feasible].groupby("order_id").machine_code.apply(sorted)
    forced = {}
    for oid, ms in feas.items():
        if len(ms) == 1: forced.setdefault(ms[0], []).append(oid)
    rep = {"horizon_days": settings.horizon_days, "available_min_per_machine": nominal,
           "calendar_label": settings.calendar_label(), "forced": {}}
    for mc, ids in forced.items():
        d = printing[(printing.machine_code == mc) & printing.order_id.isin(ids)]
        run, setup = d.run_minutes.sum(), d.setup_minutes.sum()
        rep["forced"][mc] = {"orders": sorted(ids), "n_orders": len(ids), "run_min": run, "setup_min": setup,
                             "deficit_run_min": max(run - nominal, 0), "deficit_incl_setup_min": max(run + setup - nominal, 0)}
    g = ops.groupby(["order_id", "op_seq"])
    rep["ops_total"] = g.ngroups
    rep["ops_with_excluded_machine"] = ops[~ops.feasible].groupby(["order_id", "op_seq"]).ngroups
    rep["ops_with_no_feasible_machine"] = int((~g.feasible.any()).sum())
    return rep


def compare_on_off(raw, settings, rule="FCFS", **kw):
    out = {}
    for label, flag, text in (("ON", True, ON_LABEL), ("OFF", False, OFF_LABEL)):
        r = run_plan(raw, replace(settings, enforce_colour_limit=flag), rule=rule, **kw)
        r["label"] = text; out[label] = r
    return out
