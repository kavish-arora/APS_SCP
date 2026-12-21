"""Dispatch-rule comparisons and bounded weighted search over feasible schedules."""
import math
import random
import numpy as np
import pandas as pd
from .kpi_calculations import schedule_metrics
from .planning import run_plan
from .scheduler import schedule
from .scheduling_rules import RULES

OBJECTIVES = {"makespan": "Minimise makespan", "balance": "Improve workload balance",
              "tardiness": "Minimise tardiness", "priority": "Prioritise high-priority orders"}
WEIGHTED_OBJECTIVES = {
    "makespan": ("Makespan", "makespan_min"),
    "balance": ("Workload balance", "imbalance_std_min"),
    "tardiness": ("Order tardiness", "total_tardiness_min"),
    "priority": ("High-priority flow time", "high_priority_flow_min"),
}
DEFAULT_OBJECTIVE_WEIGHTS = {"makespan": 0.35, "balance": 0.20, "tardiness": 0.35, "priority": 0.10}
# column used to rank for each objective (lower is better)
OBJ_COLUMN = {"makespan": "makespan_min", "balance": "imbalance_std_min", "tardiness": "total_tardiness_min", "priority": "high_priority_flow_min"}
OBJ_TEXT = {"makespan": "makespan", "balance": "workload imbalance (std. dev. of machine workload)", "tardiness": "total tardiness",
            "priority": "mean flow time of high-priority orders (release to completion)"}


def run_rules(raw, settings, inputs, objective="makespan", rules=None, progress_callback=None):
    """One independent plan per rule. Priority-Based is skipped while no priority convention is set."""
    out = {}
    eligible_rules = [
        r for r in (rules or RULES)
        if r != "PRIORITY" or settings.priority_convention is not None
    ]
    for index, r in enumerate(eligible_rules, start=1):
        res = run_plan(raw, settings, rule=r, objective=objective, **inputs)
        res["inputs"] = inputs; out[r] = res
        if progress_callback:
            progress_callback(index, len(eligible_rules), r)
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
    return best, " ".join(lines)


def _weighted_metric_values(plan):
    metrics = plan["metrics"]
    orders = plan["orders"].set_index("order_id")
    completion = metrics["order_completion"].set_index("order_id")
    completed = completion[completion.complete]
    high = completed.index[
        orders.loc[completed.index, "urgency_rank"] <= 2
    ] if orders.urgency_rank.notna().all() else []
    high_flow = (
        (pd.to_datetime(completed.loc[high, "completion_time"]) - orders.loc[high, "release_date"])
        .dt.total_seconds().div(60).mean()
        if len(high) else np.nan
    )
    return {
        "makespan": metrics["makespan_calendar_min"],
        "balance": metrics["workload_imbalance_std_min"],
        "tardiness": metrics["total_tardiness_min"],
        "priority": high_flow,
    }


def _weighted_fitness(plan, metric_values, weights, bounds):
    score = 0.0
    total_weight = sum(weights.values())
    for key, weight in weights.items():
        value = metric_values[key]
        if not np.isfinite(value):
            normalised = 1.0
        else:
            low, scale = bounds[key]
            normalised = (value - low) / scale
        score += weight * normalised
    score /= total_weight
    metrics = plan["metrics"]
    return (
        metrics["unscheduled_ops"],
        score,
        metrics["total_tardiness_min"],
        metrics["makespan_calendar_min"],
    )


def optimize_weighted_schedule(raw, settings, inputs, objective, weights, iterations=150, seed=7,
                               progress_callback=None):
    """Search feasible list schedules with simulated annealing and a weighted KPI fitness."""
    unknown = set(weights) - set(WEIGHTED_OBJECTIVES)
    if unknown:
        raise ValueError(f"Unknown weighted objective(s): {', '.join(sorted(unknown))}.")
    numeric = {key: float(value) for key, value in weights.items()}
    if any(not math.isfinite(value) or value < 0 for value in numeric.values()):
        raise ValueError("Objective weights must be finite and non-negative.")
    active = {key: value for key, value in numeric.items() if value > 0}
    if not active or sum(active.values()) <= 0:
        raise ValueError("Set a weight above zero for at least one objective.")
    if not isinstance(iterations, int) or iterations < 1:
        raise ValueError("Search iterations must be a positive integer.")

    if progress_callback:
        progress_callback(0.0, "Preparing baseline schedules")
    seeds_count = sum(
        1 for rule in RULES
        if rule != "PRIORITY" or settings.priority_convention is not None
    )
    total_evaluations = 2 * seeds_count + iterations
    completed_evaluations = 0

    def report(message):
        if progress_callback:
            progress_callback(
                min(completed_evaluations / total_evaluations, 1.0),
                message,
            )

    def baseline_progress(done, total, rule):
        nonlocal completed_evaluations
        completed_evaluations = done
        report(f"Building {rule} baseline ({done}/{total})")

    seeds = run_rules(
        raw, settings, inputs, objective, progress_callback=baseline_progress,
    )
    if not seeds:
        raise ValueError("No feasible dispatching-rule schedules are available as search starts.")
    completed_evaluations = len(seeds)
    seed_values = {rule: _weighted_metric_values(plan) for rule, plan in seeds.items()}
    bounds = {}
    for key in active:
        values = np.asarray([v[key] for v in seed_values.values()], dtype=float)
        finite = values[np.isfinite(values)]
        if not len(finite):
            label = WEIGHTED_OBJECTIVES[key][0]
            raise ValueError(f"{label} cannot be evaluated; check the priority convention and completed orders.")
        low, high = float(finite.min()), float(finite.max())
        bounds[key] = (low, max(high - low, abs(low), abs(high), 1.0))

    template = next(iter(seeds.values()))
    all_ops = template["ops"].drop_duplicates(["order_id", "op_seq"])
    operation_keys = [(int(r.order_id), int(r.op_seq)) for r in all_ops.itertuples()]
    calendar = template["calendar"]
    locked = [
        {**lk, "start_min": calendar.to_op(lk["start_ts"])} if "start_ts" in lk else lk
        for lk in (inputs.get("locked") or [])
    ]

    def sequence_for(plan):
        used = [(int(r.order_id), int(r.op_seq)) for r in plan["schedule"].itertuples()]
        seen = set(used)
        return used + [key for key in operation_keys if key not in seen]

    def evaluate(sequence):
        priorities = {key: float(rank) for rank, key in enumerate(sequence)}
        result = schedule(
            template["ops"], template["orders"], calendar.plan_start,
            rule="WEIGHTED", weights=inputs.get("weights"), objective=objective,
            unavailable=template["unavailable"], downtime=template["downtime_op"],
            locked=locked, horizon_minutes=template["horizon_op"], calendar=calendar,
            operation_priorities=priorities, objective_weights=active,
        )
        plan = dict(template)
        plan.update(result)
        plan["metrics"] = schedule_metrics(
            result, template["ops"], template["orders"], template["machine_codes"], calendar,
            settings.horizon_days, template["downtime_op"], template["unavailable"],
        )
        plan["inputs"] = inputs
        values = _weighted_metric_values(plan)
        return plan, values, _weighted_fitness(plan, values, active, bounds)

    best_plan = None
    best_fitness = None
    current_sequence = None
    current_fitness = None
    for index, plan in enumerate(seeds.values(), start=1):
        sequence = sequence_for(plan)
        candidate, _, fitness = evaluate(sequence)
        if best_fitness is None or fitness < best_fitness:
            best_plan, best_fitness = candidate, fitness
            current_sequence, current_fitness = sequence, fitness
        completed_evaluations = len(seeds) + index
        report(f"Evaluating baseline schedule {index}/{len(seeds)}")

    initial_score = best_fitness[1]
    rng = random.Random(seed)
    history = []
    report_interval = max(1, iterations // 100)
    for step in range(iterations):
        proposal = current_sequence.copy()
        if len(proposal) > 1:
            left, right = rng.sample(range(len(proposal)), 2)
            proposal[left], proposal[right] = proposal[right], proposal[left]
        candidate, _, fitness = evaluate(proposal)
        if fitness < best_fitness:
            best_plan, best_fitness = candidate, fitness

        if fitness[0] < current_fitness[0]:
            accept = True
        elif fitness[0] > current_fitness[0]:
            accept = False
        else:
            temperature = 0.05 * (1 - step / iterations) + 0.001
            delta = fitness[1] - current_fitness[1]
            accept = delta <= 0 or rng.random() < math.exp(-delta / temperature)
        if accept:
            current_sequence, current_fitness = proposal, fitness
        history.append({"iteration": step + 1, "best_score": best_fitness[1], "unscheduled_ops": best_fitness[0]})
        completed_evaluations += 1
        if (step + 1) % report_interval == 0 or step + 1 == iterations:
            report(f"Searching operation sequences ({step + 1}/{iterations})")

    best_plan["meta"]["rule"] = "WEIGHTED"
    best_values = _weighted_metric_values(best_plan)
    objective_results = {}
    for key, weight in active.items():
        low, scale = bounds[key]
        value = best_values[key]
        normalised = (value - low) / scale if np.isfinite(value) else 1.0
        objective_results[key] = {
            "label": WEIGHTED_OBJECTIVES[key][0],
            "weight": weight / sum(active.values()),
            "value": value,
            "normalised": normalised,
            "contribution": normalised * weight / sum(active.values()),
        }
    best_plan["optimization"] = {
        "method": "Simulated annealing over feasible operation-priority schedules",
        "objective_weights": active,
        "score": best_fitness[1],
        "initial_score": initial_score,
        "objective_results": objective_results,
        "iterations": iterations,
        "evaluations": 2 * len(seeds) + iterations,
        "history": history,
        "normalisers": bounds,
    }
    if progress_callback:
        progress_callback(1.0, "Weighted schedule generated")
    return best_plan
