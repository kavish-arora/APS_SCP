"""CP-SAT flexible job-shop optimiser. This module has no Streamlit dependency."""
from __future__ import annotations

import math
import time
from collections import defaultdict
from datetime import date, datetime

import numpy as np
import pandas as pd
from ortools.sat.python import cp_model

from ..schedule_validation import validate_schedule
from ..scheduler import schedule as dispatch_schedule
from ..kpi_calculations import schedule_metrics

OBJECTIVE_ORDER = ("tardiness", "priority", "setup", "makespan", "imbalance", "stability")
OBJECTIVE_LABELS = {
    "tardiness": "Weighted tardiness",
    "priority": "Priority-weighted flow time",
    "setup": "Total setup time",
    "makespan": "Makespan",
    "imbalance": "Workload imbalance",
    "stability": "Schedule stability",
}
OBJECTIVE_PRESETS = {
    "Balanced": {
        "tardiness": 0.30, "priority": 0.15, "setup": 0.20,
        "makespan": 0.15, "imbalance": 0.10, "stability": 0.10,
    },
    "Delivery crunch": {
        "tardiness": 0.55, "priority": 0.25, "setup": 0.05,
        "makespan": 0.10, "imbalance": 0.03, "stability": 0.02,
    },
    "Cost/efficiency": {
        "tardiness": 0.10, "priority": 0.05, "setup": 0.45,
        "makespan": 0.20, "imbalance": 0.15, "stability": 0.05,
    },
    "Disruption recovery": {
        "tardiness": 0.10, "priority": 0.10, "setup": 0.05,
        "makespan": 0.10, "imbalance": 0.10, "stability": 0.55,
    },
}
_INTEGER_SCALE = 1_000_000_000


def _validate_weights(weights):
    unknown = set(weights) - set(OBJECTIVE_ORDER)
    if unknown:
        raise ValueError(f"Unknown objective weight(s): {', '.join(sorted(unknown))}.")
    values = {key: float(weights.get(key, 0.0)) for key in OBJECTIVE_ORDER}
    if any(not math.isfinite(value) or value < 0 for value in values.values()):
        raise ValueError("Objective weights must be finite and non-negative.")
    if not any(values.values()):
        raise ValueError("Set at least one objective weight above zero.")
    return values


def _round_up(value):
    return int(math.ceil(float(value) - 1e-9))


def _round_down(value):
    return int(math.floor(float(value) + 1e-9))


def _operation_rows(problem):
    ops = problem["ops"]
    unavailable = set(problem.get("unavailable") or [])
    groups = {}
    for (order_id, op_seq), rows in ops.groupby(["order_id", "op_seq"], sort=True):
        machines = {}
        for row in rows.itertuples():
            if bool(row.feasible) and row.machine_code not in unavailable:
                duration = max(1, _round_up(row.duration_minutes))
                setup = max(0, _round_up(getattr(row, "setup_minutes", 0.0)))
                machines[row.machine_code] = {
                    "duration": duration,
                    "setup": setup,
                    "process_code": row.process_code,
                }
        groups[(order_id, op_seq)] = machines
    return groups


def _ready_min(problem, key, order, calendar):
    release = _round_up(calendar.to_op(order.release_date))
    for source in (problem.get("material_ready_times"), problem.get("material_ready_min")):
        if source:
            value = source.get(key, source.get(key[0]))
            if value is not None and pd.notna(value):
                if isinstance(value, (pd.Timestamp, datetime, date, np.datetime64, str)):
                    value = calendar.to_op(pd.Timestamp(value))
                return max(release, _round_up(value))
    ops = problem["ops"]
    candidates = ops[(ops.order_id == key[0]) & (ops.op_seq == key[1])]
    for column in ("material_ready_min", "material_ready_time"):
        if column in candidates:
            value = candidates[column].dropna()
            if len(value):
                ready = value.iloc[0]
                if column.endswith("_time"):
                    ready = calendar.to_op(pd.Timestamp(ready))
                return max(release, _round_up(ready))
    return release


def _lock_values(problem, calendar):
    inputs = problem.get("inputs") or {}
    locks = problem.get("locked", inputs.get("locked", [])) or []
    by_key = {}
    for lock in locks:
        key = (lock["order_id"], lock["op_seq"])
        start = lock.get("start_min")
        if start is None:
            start = calendar.to_op(lock["start_ts"])
        if key in by_key:
            raise ValueError(f"Operation {key[0]}-{key[1]} has more than one locked assignment.")
        by_key[key] = (lock["machine_code"], int(round(float(start))))
    return by_key


def _reference_schedule(problem, warm_start):
    if isinstance(warm_start, pd.DataFrame):
        return warm_start
    if isinstance(warm_start, dict) and isinstance(warm_start.get("schedule"), pd.DataFrame):
        return warm_start["schedule"]
    return problem.get("schedule", pd.DataFrame())


def _kpis(schedule_df, problem):
    if schedule_df.empty:
        return {
            "tardiness": 0, "priority": 0, "setup": 0, "makespan": 0,
            "imbalance": 0, "stability": 0, "moved_operations": 0,
            "total_shift_min": 0,
        }
    calendar = problem["calendar"]
    orders = problem["orders"].set_index("order_id")
    finish = schedule_df.groupby("order_id").end_min.max()
    complete = {
        oid for oid in finish.index
        if set(schedule_df.loc[schedule_df.order_id == oid, "op_seq"])
        == set(problem["ops"].loc[problem["ops"].order_id == oid, "op_seq"])
    }
    tardiness = 0
    priority_flow = 0
    for oid in complete:
        row = orders.loc[oid]
        end = _round_down(finish.loc[oid])
        due = _round_down(calendar.to_op(row.due_date))
        release = _round_up(calendar.to_op(row.release_date))
        tardiness += max(0, end - due)
        priority_flow += int(row.priority_assigned) * max(0, end - release)

    modeled_machines = problem.get("modeled_machines")
    loads = schedule_df.groupby("machine_code").duration_min.sum()
    if modeled_machines is not None:
        loads = loads.reindex(modeled_machines, fill_value=0)
    imbalance = int(math.ceil(float(loads.max() - loads.min()))) if len(loads) else 0
    setup_lookup = {
        (row.order_id, row.op_seq, row.machine_code): max(
            0, _round_up(getattr(row, "setup_minutes", 0.0)),
        )
        for row in problem["ops"].itertuples()
        if bool(row.feasible)
    }
    setup_total = sum(
        setup_lookup.get((row.order_id, row.op_seq, row.machine_code), 0)
        for row in schedule_df.itertuples()
    )
    reference = _reference_schedule(problem, None)
    ref = reference.set_index(["order_id", "op_seq"]) if len(reference) else None
    moved, shift = 0, 0
    if ref is not None:
        for row in schedule_df.itertuples():
            key = (row.order_id, row.op_seq)
            if key not in ref.index:
                continue
            old = ref.loc[key]
            if isinstance(old, pd.DataFrame):
                old = old.iloc[0]
            delta = abs(int(row.start_min) - int(round(float(old.start_min))))
            is_moved = delta > 0 or row.machine_code != old.machine_code
            moved += int(is_moved)
            shift += delta
    return {
        "tardiness": int(tardiness),
        "priority": int(priority_flow),
        "setup": int(setup_total),
        "makespan": int(math.ceil(float(schedule_df.end_min.max() - schedule_df.start_min.min()))),
        "imbalance": imbalance,
        "stability": int(moved * 60 + shift),
        "moved_operations": int(moved),
        "total_shift_min": int(shift),
    }


def _prepare_schedule(problem, selected):
    calendar = problem["calendar"]
    orders = problem["orders"].set_index("order_id")
    ops = problem["ops"]
    seqs = ops.groupby("order_id").op_seq.max().to_dict()
    rows = []
    setup_total = 0
    for (order_id, op_seq), (machine, start, end, duration, setup, locked) in selected.items():
        operation = ops[(ops.order_id == order_id) & (ops.op_seq == op_seq)].iloc[0]
        order = orders.loc[order_id]
        setup_total += setup
        rows.append({
            "order_id": order_id,
            "operation_id": f"{order_id}-{op_seq}",
            "op_seq": op_seq,
            "process_code": operation.process_code,
            "machine_code": machine,
            "start_min": start,
            "end_min": end,
            "duration_min": duration,
            "start_time": calendar.to_cal(start, "start"),
            "end_time": calendar.to_cal(end, "end"),
            "priority_raw": order.priority_raw,
            "priority_assigned": order.priority_assigned,
            "priority_level": order.priority_level,
            "assignment_source": "MANUAL_LOCKED" if locked else "CP_SAT",
            "status": (
                "SCHEDULED_BEYOND_HORIZON"
                if problem.get("horizon_op") is not None and end > problem["horizon_op"]
                else "SCHEDULED"
            ),
        })
    result = pd.DataFrame(rows)
    if len(result):
        result = result.sort_values(["start_min", "machine_code", "order_id", "op_seq"]).reset_index(drop=True)
    result.attrs["total_setup_min"] = setup_total
    return result, seqs


def _fallback_schedule(problem, rule, objective="makespan"):
    locks = _lock_values(problem, problem["calendar"])
    orders = problem["orders"].set_index("order_id")
    ready_times = {
        key: _ready_min(problem, key, orders.loc[key[0]], problem["calendar"])
        for key, alternatives in _operation_rows(problem).items() if alternatives
    }
    integer_ops = problem["ops"].copy()
    integer_ops["duration_minutes"] = integer_ops.duration_minutes.map(
        lambda value: max(1, _round_up(value)),
    )
    return dispatch_schedule(
        integer_ops, problem["orders"], problem["calendar"].plan_start,
        rule=rule, weights=(problem.get("inputs") or {}).get("weights"),
        objective=objective, unavailable=problem.get("unavailable"),
        downtime=problem.get("downtime_op"),
        operation_ready_times=ready_times,
        locked=[
            {
                "order_id": order_id, "op_seq": op_seq,
                "machine_code": machine, "start_min": start,
            }
            for (order_id, op_seq), (machine, start) in locks.items()
        ],
        horizon_minutes=problem.get("horizon_op"), calendar=problem["calendar"],
    )


def optimise(problem, weights, time_limit_s=30, gap=0.01, warm_start=None,
             progress_callback=None):
    """Solve a prepared plan from ``run_plan`` and preserve its schedule result shape.

    Times are integer operating minutes. Optional ``material_ready_times`` may map an
    ``(order_id, op_seq)`` key (or order id) to an operating-minute value or timestamp.
    """
    objective_weights = _validate_weights(weights)
    if not math.isfinite(float(time_limit_s)) or float(time_limit_s) <= 0:
        raise ValueError("The solve time limit must be a positive number of seconds.")
    if not math.isfinite(float(gap)) or float(gap) < 0:
        raise ValueError("The relative gap must be a non-negative number.")
    required = {"ops", "orders", "calendar", "schedule"}
    missing = required - set(problem)
    if missing:
        raise ValueError(f"Problem is missing required plan fields: {', '.join(sorted(missing))}.")
    if progress_callback:
        progress_callback(0.02, "Preparing CP-SAT problem and dispatch-rule baselines")

    calendar = problem["calendar"]
    groups = _operation_rows(problem)
    orders = problem["orders"].set_index("order_id")
    ops = problem["ops"]
    seqs = ops.groupby("order_id").op_seq.max().to_dict()
    unavailable = set(problem.get("unavailable") or [])
    downtime = problem.get("downtime_op") or {}
    locks = _lock_values(problem, calendar)
    active_keys = set()
    for oid in seqs:
        for seq in range(1, int(seqs[oid]) + 1):
            key = (oid, seq)
            if not groups.get(key):
                break
            active_keys.add(key)
    machine_set = sorted(
        {machine for key in active_keys for machine in groups[key]},
        key=lambda machine: int(str(machine)[1:]) if str(machine)[1:].isdigit() else str(machine),
    )

    rules = ["FCFS", "SPT", "EDD"]
    if problem["orders"].urgency_rank.notna().all():
        rules.append("PRIORITY")
    baselines = {}
    for rule in rules:
        candidate = _fallback_schedule(problem, rule)
        if candidate["rejected_locks"]:
            continue
        candidate_schedule = candidate["schedule"]
        invalid = validate_schedule(
            candidate_schedule, ops, problem["orders"], calendar, unavailable, downtime,
        )
        if not invalid:
            baselines[rule] = candidate_schedule
        if progress_callback:
            progress_callback(
                min(0.05 + 0.04 * len(baselines) / max(len(rules), 1), 0.1),
                f"Built {rule} baseline",
            )
    if not baselines:
        raise ValueError("No feasible dispatch-rule schedule is available as a CP-SAT warm start.")

    reference = _reference_schedule(problem, warm_start)
    if reference is None or reference.empty:
        reference = baselines.get("FCFS", next(iter(baselines.values())))
    scoring_problem = dict(problem)
    scoring_problem["schedule"] = reference
    scoring_problem["modeled_machines"] = machine_set

    def evaluate(schedule_df):
        return _kpis(schedule_df, scoring_problem)

    baseline_values = {name: evaluate(sch) for name, sch in baselines.items()}
    scales = {}
    for name in OBJECTIVE_ORDER:
        values = [value[name] for value in baseline_values.values()]
        scales[name] = float(max(values)) if max(values, default=0) > 0 else 1.0
    weight_total = sum(objective_weights.values())

    def score(values):
        return sum(
            objective_weights[key] * values[key] / scales[key]
            for key in OBJECTIVE_ORDER
        ) / weight_total

    best_rule, fallback_df = min(
        baselines.items(), key=lambda item: score(evaluate(item[1])),
    )
    fallback_values = evaluate(fallback_df)
    fallback_score = score(fallback_values)

    model = cp_model.CpModel()
    release_mins = [
        _ready_min(problem, key, orders.loc[key[0]], calendar)
        for key in active_keys
    ]
    max_end = max(
        [0, *( _round_up(calendar.to_op(orders.loc[oid].due_date)) for oid in seqs )]
        + release_mins
    ) + sum(
        max(alternative["duration"] for alternative in groups[key].values())
        for key in active_keys
    ) + sum(
        max(0, _round_up(end) - _round_down(start))
        for intervals in downtime.values()
        for start, end in intervals
    ) + 1
    starts, ends, selected, intervals_by_machine = {}, {}, {}, defaultdict(list)
    setup_terms = []
    for key in sorted(active_keys):
        oid, seq = key
        ready = _ready_min(problem, key, orders.loc[oid], calendar)
        start = model.NewIntVar(ready, max_end, f"start_{oid}_{seq}")
        end = model.NewIntVar(ready, max_end, f"end_{oid}_{seq}")
        starts[key], ends[key] = start, end
        machine_vars = []
        for machine, alternative in groups[key].items():
            choose = model.NewBoolVar(f"use_{oid}_{seq}_{machine}")
            interval = model.NewOptionalIntervalVar(
                start, alternative["duration"], end, choose,
                f"interval_{oid}_{seq}_{machine}",
            )
            model.Add(end == start + alternative["duration"]).OnlyEnforceIf(choose)
            selected[(key, machine)] = choose
            machine_vars.append(choose)
            intervals_by_machine[machine].append(interval)
            setup_terms.append(alternative["setup"] * choose)
        model.AddExactlyOne(machine_vars)

        if seq > 1 and (oid, seq - 1) in ends:
            model.Add(start >= ends[(oid, seq - 1)])
        if key in locks:
            machine, fixed_start = locks[key]
            choice = selected.get((key, machine))
            if choice is None:
                model.AddBoolOr([])
            else:
                model.Add(choice == 1)
                model.Add(start == fixed_start)

    downtime_intervals = []
    for machine, intervals in downtime.items():
        for index, (start, end) in enumerate(intervals):
            down_start, down_end = _round_down(start), _round_up(end)
            if down_end <= 0 or down_start >= max_end:
                continue
            down_start = max(0, down_start)
            down_end = min(max_end, down_end)
            if down_end > down_start:
                downtime_intervals.append(
                    (machine, model.NewFixedSizeIntervalVar(
                        down_start, down_end - down_start, f"downtime_{machine}_{index}",
                    ))
                )
    for machine in machine_set:
        intervals = list(intervals_by_machine[machine])
        intervals.extend(interval for down_machine, interval in downtime_intervals if down_machine == machine)
        if intervals:
            model.AddNoOverlap(intervals)

    for oid, seq in locks:
        if (oid, seq) not in active_keys:
            model.AddBoolOr([])

    # Machine loads include only machines that can be selected in this model.
    loads = {}
    for machine in machine_set:
        terms = [
            groups[key][machine]["duration"] * selected[(key, machine)]
            for key in active_keys if machine in groups[key]
        ]
        load = model.NewIntVar(0, max_end * max(1, len(active_keys)), f"load_{machine}")
        model.Add(load == sum(terms))
        loads[machine] = load
    max_load = model.NewIntVar(0, max_end * max(1, len(active_keys)), "max_load")
    min_load = model.NewIntVar(0, max_end * max(1, len(active_keys)), "min_load")
    if loads:
        model.AddMaxEquality(max_load, list(loads.values()))
        model.AddMinEquality(min_load, list(loads.values()))
    else:
        model.Add(max_load == 0)
        model.Add(min_load == 0)
    imbalance = model.NewIntVar(0, max_end * max(1, len(active_keys)), "load_imbalance")
    model.Add(imbalance == max_load - min_load)

    order_completion = {}
    for oid, last_seq in seqs.items():
        final_key = (oid, int(last_seq))
        if final_key in ends:
            order_completion[oid] = ends[final_key]
    tardiness_vars, flow_terms, late_critical = [], [], []
    complete_orders = [
        oid for oid, last_seq in seqs.items()
        if all((oid, seq) in ends for seq in range(1, int(last_seq) + 1))
    ]
    for oid in complete_orders:
        order = orders.loc[oid]
        completion = order_completion[oid]
        due = _round_down(calendar.to_op(order.due_date))
        release = _round_up(calendar.to_op(order.release_date))
        tardy = model.NewIntVar(0, max_end, f"tardiness_{oid}")
        model.AddMaxEquality(tardy, [completion - due, 0])
        tardiness_vars.append(tardy)
        flow_terms.append(int(order.priority_assigned) * (completion - release))
        if int(order.priority_assigned) == 5 and problem.get("lexicographic_critical", False):
            late = model.NewBoolVar(f"late_critical_{oid}")
            model.Add(completion >= due + 1).OnlyEnforceIf(late)
            model.Add(completion <= due).OnlyEnforceIf(late.Not())
            late_critical.append(late)

    makespan = model.NewIntVar(0, max_end, "makespan")
    if ends:
        last_completion = model.NewIntVar(0, max_end, "last_completion")
        first_start = model.NewIntVar(0, max_end, "first_start")
        model.AddMaxEquality(last_completion, list(ends.values()))
        model.AddMinEquality(first_start, list(starts.values()))
        model.Add(makespan == last_completion - first_start)
    else:
        model.Add(makespan == 0)

    reference_by_key = {}
    if len(reference):
        reference_by_key = {
            (row.order_id, row.op_seq): row
            for row in reference.itertuples()
        }
    moved_vars, shift_vars = [], []
    for key in active_keys:
        old = reference_by_key.get(key)
        if old is None:
            continue
        old_start = int(round(float(old.start_min)))
        old_machine = old.machine_code
        same_start = model.NewBoolVar(f"same_start_{key[0]}_{key[1]}")
        model.Add(starts[key] == old_start).OnlyEnforceIf(same_start)
        model.Add(starts[key] != old_start).OnlyEnforceIf(same_start.Not())
        same_machine = selected.get((key, old_machine))
        same = model.NewBoolVar(f"same_assignment_{key[0]}_{key[1]}")
        if same_machine is None:
            model.Add(same == 0)
        else:
            model.AddBoolAnd([same_start, same_machine]).OnlyEnforceIf(same)
            model.AddBoolOr([same_start.Not(), same_machine.Not()]).OnlyEnforceIf(same.Not())
        moved = model.NewIntVar(0, 1, f"moved_{key[0]}_{key[1]}")
        model.Add(moved == 1 - same)
        shift = model.NewIntVar(0, max_end, f"shift_{key[0]}_{key[1]}")
        model.AddAbsEquality(shift, starts[key] - old_start)
        moved_vars.append(moved)
        shift_vars.append(shift)
    stability = 60 * sum(moved_vars) + sum(shift_vars)

    objective_vars = {
        "tardiness": sum(tardiness_vars),
        "priority": sum(flow_terms),
        "setup": sum(setup_terms),
        "makespan": makespan,
        "imbalance": imbalance,
        "stability": stability,
    }
    coefficients = {
        key: max(1, int(round(
            objective_weights[key] / weight_total * _INTEGER_SCALE / scales[key]
        ))) if objective_weights[key] > 0 else 0
        for key in OBJECTIVE_ORDER
    }
    weighted_expr = sum(coefficients[key] * objective_vars[key] for key in OBJECTIVE_ORDER)
    lex_value = sum(late_critical)
    if late_critical:
        objective_upper_bounds = {
            "tardiness": max_end * max(1, len(complete_orders)),
            "priority": 5 * max_end * max(1, len(complete_orders)),
            "setup": max_end * max(1, len(active_keys)),
            "makespan": max_end,
            "imbalance": max_end * max(1, len(active_keys)),
            "stability": (max_end + 60) * max(1, len(active_keys)),
        }
        upper_bound = sum(
            coefficients[key] * objective_upper_bounds[key]
            for key in OBJECTIVE_ORDER
        )
        model.Minimize((upper_bound + 1) * lex_value + weighted_expr)
    else:
        model.Minimize(weighted_expr)

    warm_schedule = fallback_df
    warm_values = evaluate(warm_schedule)
    hint_by_key = {
        (row.order_id, row.op_seq): row
        for row in warm_schedule.itertuples()
    }
    for key in active_keys:
        row = hint_by_key.get(key)
        if row is None:
            continue
        model.AddHint(starts[key], int(round(float(row.start_min))))
        model.AddHint(ends[key], int(round(float(row.end_min))))
        for machine in groups[key]:
            model.AddHint(selected[(key, machine)], int(machine == row.machine_code))

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 8
    solver.parameters.max_time_in_seconds = float(time_limit_s)
    solver.parameters.relative_gap_limit = float(gap)
    started = time.perf_counter()
    if progress_callback:
        progress_callback(0.12, "CP-SAT is searching for a feasible weighted schedule")

    class _ProgressCallback(cp_model.CpSolverSolutionCallback):
        def __init__(self):
            super().__init__()
            self.solution_count = 0

        def on_solution_callback(self):
            self.solution_count += 1

    solution_callback = _ProgressCallback()
    solver_status = solver.Solve(model, solution_callback)
    solve_time = time.perf_counter() - started
    if progress_callback:
        progress_callback(
            0.97,
            f"CP-SAT search ended after {solution_callback.solution_count} incumbent solution(s)",
        )
    if solver_status == cp_model.MODEL_INVALID:
        raise ValueError(f"CP-SAT rejected the model: {solver.StatusName(solver_status)}.")

    status_names = {
        cp_model.OPTIMAL: "OPTIMAL",
        cp_model.FEASIBLE: "FEASIBLE",
        cp_model.INFEASIBLE: "INFEASIBLE",
        cp_model.MODEL_INVALID: "INFEASIBLE",
        cp_model.UNKNOWN: "FEASIBLE",
    }
    status = status_names.get(solver_status, "INFEASIBLE")
    fallback_used = solver_status == cp_model.UNKNOWN
    selected_rows = {}
    accepted_solver_solution = solver_status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    solver_candidate_score = None
    solver_candidate_values = None
    if accepted_solver_solution:
        for key in active_keys:
            machine = next(
                (m for m in groups[key] if solver.Value(selected[(key, m)])),
                None,
            )
            if machine is None:
                continue
            start = solver.Value(starts[key])
            duration = groups[key][machine]["duration"]
            selected_rows[key] = (
                machine, start, start + duration, duration,
                groups[key][machine]["setup"], key in locks,
            )
        result_schedule, _ = _prepare_schedule(problem, selected_rows)
        result_values = evaluate(result_schedule)
        result_score = score(result_values)
        solver_candidate_score = result_score
        solver_candidate_values = result_values
        if result_score > fallback_score + 1e-10:
            result_schedule = fallback_df.copy()
            result_values = fallback_values
            result_score = fallback_score
            fallback_used = True
    else:
        result_schedule = fallback_df.copy()
        result_values = fallback_values
        result_score = fallback_score

    result_schedule.attrs["total_setup_min"] = sum(
        int(row.duration_min) * 0 for row in result_schedule.itertuples()
    ) if not selected_rows else sum(
        data[4] for data in selected_rows.values()
    )
    contributions = {
        key: objective_weights[key] / weight_total * result_values[key] / scales[key]
        for key in OBJECTIVE_ORDER if objective_weights[key] > 0
    }
    gap_percent = None
    best_bound = None
    objective_value = None
    if accepted_solver_solution and not fallback_used:
        objective_value = float(solver.ObjectiveValue())
        best_bound = float(solver.BestObjectiveBound())
        gap_percent = (
            0.0 if solver_status == cp_model.OPTIMAL
            else abs(objective_value - best_bound) / max(abs(objective_value), 1.0) * 100
        )
    plan = dict(problem)
    plan.update({
        "schedule": result_schedule,
        "unscheduled": problem.get("unscheduled", pd.DataFrame()).copy(),
        "rejected_locks": [],
        "meta": {**problem.get("meta", {}), "rule": "WEIGHTED", "objective": "weighted"},
        "status": status,
        "objective_value": objective_value,
        "weighted_score": result_score,
        "best_bound": best_bound,
        "gap_percent": gap_percent,
        "solve_time_s": solve_time,
        "kpi_values": result_values,
        "normalised_contributions": contributions,
        "optimization": {
            "method": "Google OR-Tools CP-SAT",
            "status": status,
            "solver_status": solver.StatusName(solver_status),
            "objective_value": objective_value,
            "weighted_score": result_score,
            "best_bound": best_bound,
            "gap_percent": gap_percent,
            "solve_time_s": solve_time,
            "objective_weights": {
                key: value / weight_total for key, value in objective_weights.items()
            },
            "kpi_values": result_values,
            "normalised_contributions": contributions,
            "normalisers": scales,
            "heuristic_scores": {
                key: score(value) for key, value in baseline_values.items()
            },
            "heuristic_kpis": baseline_values,
            "best_heuristic": best_rule,
            "best_heuristic_score": fallback_score,
            "solver_candidate_score": solver_candidate_score,
            "solver_candidate_kpis": solver_candidate_values,
            "warm_start_kpis": warm_values,
            "fallback_source": best_rule,
            "fallback_used": fallback_used,
            "time_limit_s": float(time_limit_s),
            "relative_gap_limit": float(gap),
            "lexicographic_critical_late": (
                solver.Value(lex_value) if late_critical
                and solver_status in (cp_model.OPTIMAL, cp_model.FEASIBLE) else None
            ),
        },
    })
    if "machine_codes" in plan:
        plan["metrics"] = schedule_metrics(
            plan, plan["ops"], plan["orders"], plan["machine_codes"],
            plan["calendar"], plan.get("settings").horizon_days
            if plan.get("settings") is not None else 0,
            plan.get("downtime_op"), plan.get("unavailable"),
        )
    if progress_callback:
        progress_callback(1.0, f"CP-SAT finished: {status}")
    return plan
