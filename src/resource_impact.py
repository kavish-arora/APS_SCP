"""What does a resource change do to the schedule? Previews run the real scheduler with the change applied;
nothing is saved until the user commits. Used by Resource Management and (later) the what-if scenarios."""
import copy
import numpy as np
import pandas as pd
from .planning import run_plan, run_weighted_plan
from .scheduling.cpsat_optimizer import OBJECTIVE_PRESETS


def apply_change(inputs, change):
    new = {k: (v.copy() if isinstance(v, pd.DataFrame) else copy.deepcopy(v)) for k, v in inputs.items()}
    m = change.get("machine")
    if change["type"] == "urgent_order":
        uo = new.get("user_orders")
        used = [1000] + (list(uo.order_id) if uo is not None and len(uo) else [])
        nid = max(used) + 1; change["new_order_id"] = nid
        row = pd.DataFrame([{"order_id": nid, "product_id": int(change["product_id"]), "running_meter": float(change["running_meter"]),
                             "priority_assigned": int(change["priority"]), "release_date": pd.Timestamp(change["release"]),
                             "due_date": pd.Timestamp(change["due"]), "status": None, "include_in_schedule": True, "created": "scenario"}])
        new["user_orders"] = row if uo is None or not len(uo) else pd.concat([uo, row], ignore_index=True)
    elif change["type"] == "priority":
        new["priority_overrides"] = {**(new.get("priority_overrides") or {}), int(change["order_id"]): int(change["priority"])}
    elif change["type"] == "unavailable":
        (new["unavailable"].add if change["value"] else new["unavailable"].discard)(m)
    elif change["type"] == "downtime":
        row = pd.DataFrame([{"id": -1, "machine_code": m, "start": pd.Timestamp(change["start"]),
                             "end": pd.Timestamp(change["end"]), "reason": change.get("reason", "")}])
        new["downtime_events"] = pd.concat([new["downtime_events"], row], ignore_index=True)
    elif change["type"] == "capacity":
        new["capacity"][m] = {"hours": change["hours"], "pct": change["pct"]}
    else:
        raise ValueError(f"Unknown change type {change['type']}")
    return new


def _direct(base_sched, calendar, change):
    if change["type"] == "priority": return set(base_sched[base_sched.order_id == int(change["order_id"])].operation_id)
    if change["type"] == "urgent_order": return set()
    s, m = base_sched, change["machine"]
    on_m = s[s.machine_code == m]
    if change["type"] == "downtime":
        a, b = calendar.to_op(change["start"]), calendar.to_op(change["end"])
        return set(on_m[(on_m.start_min < b) & (on_m.end_min > a)].operation_id)
    if change["type"] == "unavailable" and not change["value"]:
        return set()
    return set(on_m.operation_id)


def _why(status, change, rule, direct):
    t = change["type"]
    if status == "Unchanged": return "Directly affected but kept its assignment" if direct else ""
    if status.startswith("New"): return "Operation of the added urgent order"
    if status == "Unscheduled": return "No feasible machine remains for this step (see unscheduled list)"
    if t in ("unavailable", "downtime"):
        return f"Machine {change['machine']} unavailable at its slot" if direct else "Shifted because other operations were reassigned or delayed"
    if t == "capacity": return f"Duration on {change['machine']} changed" if direct else "Shifted by changed durations on a shared machine"
    if t == "urgent_order": return "Displaced by the urgent order under " + rule
    if t == "priority":
        return "Its priority score changed the dispatch order" if direct and rule == "PRIORITY" else "Moved because the re-prioritised order took or released capacity"
    return ""


def impact_preview(raw, settings, base_plan, change, rule, objective="makespan",
                   objective_weights=None, iterations=150, progress_callback=None,
                   time_limit_s=30, gap=0.01):
    inputs = apply_change(base_plan["inputs"], change)
    if rule == "WEIGHTED":
        scen = run_weighted_plan(
            raw, settings, inputs, objective_weights or OBJECTIVE_PRESETS["Balanced"],
            time_limit_s=time_limit_s, gap=gap, warm_start=base_plan,
            progress_callback=progress_callback,
        )
    else:
        scen = run_plan(raw, settings, rule=rule, objective=objective, **inputs)
    scen["inputs"] = inputs
    b, n = base_plan["schedule"], scen["schedule"]
    direct = _direct(b, base_plan["calendar"], change)
    j = b.set_index("operation_id")[["order_id", "op_seq", "process_code", "machine_code", "start_time", "end_time", "start_min"]].join(
        n.set_index("operation_id")[["machine_code", "start_time", "end_time", "start_min"]], rsuffix="_new", how="outer")
    uns = scen["unscheduled"]
    uns_ids = {f"{r.order_id}-{r.op_seq}" for r in uns.itertuples()} if not uns.empty else set()
    elig = base_plan["ops"][base_plan["ops"].feasible].groupby(["order_id", "op_seq"]).machine_code.apply(set).to_dict()
    down_now = scen["unavailable"]
    rows = []
    for oid, r in j.iterrows():
        if oid in uns_ids or (pd.isna(r.machine_code_new) and not pd.isna(r.machine_code)):
            status = "Unscheduled"
        elif pd.isna(r.machine_code):
            status = "New (added order)"
        elif r.machine_code != r.machine_code_new:
            status = f"Reassigned to {r.machine_code_new}"
        elif abs(r.start_min_new - r.start_min) > 1:
            status = "Moved (same machine)"
        else:
            status = "Unchanged"
        if status != "Unchanged" or oid in direct:
            alts = sorted(elig.get((r.order_id, r.op_seq), set()) - down_now - {r.machine_code}, key=lambda x: int(x[1:])) if not pd.isna(r.machine_code) else []
            rows.append({"operation_id": oid, "order_id": r.order_id, "op_seq": r.op_seq, "process": r.process_code,
                         "directly_affected": oid in direct, "current_machine": r.machine_code, "current_start": r.start_time,
                         "alternative_machines": ", ".join(alts) or "none",
                         "new_machine": r.machine_code_new, "new_start": r.start_time_new, "result": status,
                         "why": _why(status, change, rule, oid in direct)})
    table = pd.DataFrame(rows)
    bm, nm = base_plan["metrics"], scen["metrics"]
    changed = table[table.result != "Unchanged"] if len(table) else table
    summary = {
        "ops_directly_affected": len(direct), "ops_changed": len(changed),
        "orders_affected": int(changed.order_id.nunique()) if len(changed) else 0,
        "machines_affected": sorted((set(changed.current_machine.dropna()) | set(changed.new_machine.dropna())), key=lambda x: int(x[1:])) if len(changed) else [],
        "makespan_before": bm["makespan_calendar_min"], "makespan_after": nm["makespan_calendar_min"],
        "tardiness_before": bm["total_tardiness_min"], "tardiness_after": nm["total_tardiness_min"],
        "tardy_before": bm["tardy_orders"], "tardy_after": nm["tardy_orders"],
        "unscheduled_before": bm["unscheduled_ops"], "unscheduled_after": nm["unscheduled_ops"],
        "util_before": bm["avg_utilisation"], "util_after": nm["avg_utilisation"],
        "bottleneck_before": bm["bottleneck_machine"], "bottleneck_after": nm["bottleneck_machine"],
        "busy_before": bm["capacity"].set_index("machine_code").busy_min_total.to_dict(),
        "busy_after": nm["capacity"].set_index("machine_code").busy_min_total.to_dict(),
        "rule_uses_priority": rule == "PRIORITY",
    }
    return {"change": change, "scenario": scen, "table": table, "summary": summary, "unscheduled": uns,
            "rejected_locks": scen["rejected_locks"]}
