"""Compare dispatching rules and pick the best schedule FOUND under a chosen objective.
These are heuristics: results are the best of the rules tried, not a proven global optimum."""
import numpy as np
import pandas as pd
from .planning import run_plan
from .scheduling_rules import RULES

OBJECTIVES = {"makespan": "Minimise makespan", "balance": "Improve workload balance",
              "tardiness": "Minimise tardiness", "priority": "Prioritise high-priority orders"}
# column used to rank for each objective (lower is better)
OBJ_COLUMN = {"makespan": "makespan_min", "balance": "imbalance_std_min", "tardiness": "total_tardiness_min", "priority": "high_priority_flow_min"}
OBJ_TEXT = {"makespan": "makespan", "balance": "workload imbalance (std. dev. of machine workload)", "tardiness": "total tardiness",
            "priority": "mean flow time of high-priority orders (release to completion)"}


def run_rules(raw, settings, inputs, objective="makespan", rules=None):
    """One independent plan per rule. Priority-Based is skipped while no priority convention is set."""
    out = {}
    for r in (rules or RULES):
        if r == "PRIORITY" and settings.priority_convention is None: continue
        res = run_plan(raw, settings, rule=r, objective=objective, **inputs)
        res["inputs"] = inputs; out[r] = res
    return out


def comparison_table(results):
    rows = []
    for rule, p in results.items():
        m, o = p["metrics"], p["orders"].set_index("order_id")
        oc = m["order_completion"].set_index("order_id")
        done = oc[oc.complete]
        hp = done.index[o.loc[done.index, "urgency_rank"] <= 2] if o.urgency_rank.notna().all() else []
        flow = ((pd.to_datetime(done.loc[hp, "completion_time"]) - o.loc[hp, "release_date"]).dt.total_seconds() / 60).mean() if len(hp) else np.nan
        rows.append({"rule": rule, "makespan_min": m["makespan_calendar_min"], "avg_util": m["avg_utilisation"], "max_util": m["max_utilisation"],
                     "imbalance_std_min": m["workload_imbalance_std_min"], "total_tardiness_min": m["total_tardiness_min"],
                     "tardy_orders": m["tardy_orders"], "on_time_orders": int((oc.complete & ~oc.tardy).sum()), "completed_orders": int(oc.complete.sum()),
                     "incomplete_orders": m["incomplete_orders"], "unscheduled_ops": m["unscheduled_ops"], "high_priority_flow_min": flow,
                     "high_priority_tardiness_min": float(done.loc[hp, "tardiness_calendar_min"].sum()) if len(hp) else np.nan})
    return pd.DataFrame(rows).set_index("rule")


def choose_best(table, objective):
    """Returns (rule, explanation). Fewer unscheduled operations always ranks first: a plan that drops work is not
    'faster'. Then the objective column; remaining ties are broken by total tardiness, then makespan."""
    col = OBJ_COLUMN[objective]
    if table[col].isna().all():
        return None, f"The objective '{OBJECTIVES[objective]}' cannot be evaluated: it needs a priority convention (Settings) and orders in the High band."
    t = table.assign(_k=table[col].fillna(np.inf)).sort_values(["unscheduled_ops", "_k", "total_tardiness_min", "makespan_min"])
    best = t.index[0]
    b = t.loc[best]
    lines = [f"**{best}** gave the best schedule found for *{OBJECTIVES[objective].lower()}*."]
    if len(t) > 1:
        second = t.index[1]; s = t.loc[second]
        if b.unscheduled_ops < s.unscheduled_ops:
            lines.append(f"It left {int(b.unscheduled_ops)} operations unscheduled against {int(s.unscheduled_ops)} for {second}, which ranks first.")
        else:
            bv, sv = b[col], s[col]
            if bv == sv: lines.append(f"It tied with {second} on {OBJ_TEXT[objective]}; the tie was broken by total tardiness, then makespan.")
            else:
                pct = (sv - bv) / sv * 100 if sv else 0
                unit = lambda v: f"{v / 1440:.1f} d" if col != "imbalance_std_min" else f"{v / 60:.0f} h"
                lines.append(f"Its {OBJ_TEXT[objective]} was {unit(bv)} versus {unit(sv)} for {second}, the next best ({pct:.1f}% lower).")
    best_ms, best_td = t.makespan_min.idxmin(), t.total_tardiness_min.idxmin()
    notes = []
    if objective != "makespan" and best != best_ms:
        notes.append(f"{best_ms} has the shortest makespan ({t.loc[best_ms, 'makespan_min'] / 1440:.1f} d vs {b.makespan_min / 1440:.1f} d)")
    if objective != "tardiness" and best != best_td:
        notes.append(f"{best_td} has the lowest total tardiness ({t.loc[best_td, 'total_tardiness_min'] / 1440:.0f} d vs {b.total_tardiness_min / 1440:.0f} d)")
    if notes: lines.append("Trade-off: " + "; ".join(notes) + ". The shortest makespan is not automatically the best schedule.")
    lines.append("This is the best of the dispatching rules tried, not a proven optimum.")
    return best, " ".join(lines)
