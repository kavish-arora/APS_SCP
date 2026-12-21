import itertools

import pandas as pd

from src.planning_calendar import PlanningCalendar
from src.schedule_validation import validate_schedule
from src.scheduler import schedule as dispatch_schedule
from src.scheduling.cpsat_optimizer import optimise


def _problem(order_specs, machine_codes=("M1", "M2"), downtime=None, locks=None):
    start = pd.Timestamp("2026-01-05")
    calendar = PlanningCalendar(start)
    order_rows, operation_rows = [], []
    for order_id, priority, due_min, duration in order_specs:
        order_rows.append({
            "order_id": order_id,
            "priority_raw": priority,
            "priority_assigned": priority,
            "priority_level": {5: "Critical", 1: "Lowest"}.get(priority, "Medium"),
            "urgency_rank": 6 - priority,
            "release_date": start,
            "due_date": start + pd.Timedelta(minutes=due_min),
        })
        for machine in machine_codes:
            operation_rows.append({
                "order_id": order_id,
                "op_seq": 1,
                "process_code": "P1",
                "machine_code": machine,
                "feasible": True,
                "infeasible_reason": "",
                "duration_minutes": duration,
                "setup_minutes": 0,
            })
    orders = pd.DataFrame(order_rows)
    ops = pd.DataFrame(operation_rows)
    raw_plan = dispatch_schedule(
        ops, orders, start, rule="FCFS", downtime=downtime or {},
        locked=locks or [], calendar=calendar,
    )
    return {
        "ops": ops,
        "orders": orders,
        "schedule": raw_plan["schedule"],
        "unscheduled": raw_plan["unscheduled"],
        "rejected_locks": raw_plan["rejected_locks"],
        "calendar": calendar,
        "machine_codes": list(machine_codes),
        "horizon_op": 1000,
        "downtime_op": downtime or {},
        "unavailable": set(),
        "inputs": {"locked": locks or []},
    }


def test_four_order_schedule_is_proven_optimal_and_matches_brute_force():
    problem = _problem([(1, 5, 50, 1), (2, 4, 50, 1), (3, 3, 50, 1), (4, 2, 50, 1)])
    result = optimise(problem, {"makespan": 1.0}, time_limit_s=10, gap=0)

    brute_force_best = min(
        max(sum(1 for _ in allocation if _ == machine) for machine in ("M1", "M2"))
        for allocation in itertools.product(("M1", "M2"), repeat=4)
    )
    assert result["status"] == "OPTIMAL"
    assert result["kpi_values"]["makespan"] == brute_force_best == 2
    assert validate_schedule(
        result["schedule"], result["ops"], result["orders"], result["calendar"],
    ) == []


def test_cp_sat_score_is_no_worse_than_heuristics_and_respects_locks_and_downtime():
    locked = [{"order_id": 1, "op_seq": 1, "machine_code": "M1", "start_min": 5}]
    problem = _problem(
        [(1, 5, 50, 2), (2, 4, 50, 2), (3, 3, 50, 2), (4, 2, 50, 2)],
        downtime={"M2": [(0, 5)]},
        locks=locked,
    )
    result = optimise(
        problem, {"tardiness": 0.5, "makespan": 0.5},
        time_limit_s=10, gap=0,
    )

    assert result["optimization"]["weighted_score"] <= (
        result["optimization"]["best_heuristic_score"] + 1e-9
    )
    row = result["schedule"].set_index("operation_id").loc["1-1"]
    assert (row.machine_code, row.start_min) == ("M1", 5)
    assert not (
        (result["schedule"].machine_code == "M2")
        & (result["schedule"].start_min < 5)
        & (result["schedule"].end_min > 0)
    ).any()
    assert validate_schedule(
        result["schedule"], result["ops"], result["orders"], result["calendar"],
        downtime=result["downtime_op"],
    ) == []


def test_weight_changes_prioritize_due_critical_order_or_early_due_order():
    problem = _problem([(1, 5, 100, 10), (2, 1, 0, 10)], machine_codes=("M1",))
    delivery = optimise(
        problem, {"tardiness": 1.0}, time_limit_s=10, gap=0,
    )
    critical = optimise(
        problem, {"priority": 1.0}, time_limit_s=10, gap=0,
    )

    assert delivery["schedule"].sort_values("start_min").order_id.tolist() == [2, 1]
    assert critical["schedule"].sort_values("start_min").order_id.tolist() == [1, 2]


def test_operation_material_ready_time_is_a_hard_start_bound():
    problem = _problem([(1, 5, 50, 2)], machine_codes=("M1",))
    problem["material_ready_times"] = {(1, 1): 10}
    result = optimise(problem, {"makespan": 1.0}, time_limit_s=10, gap=0)

    assert result["schedule"].iloc[0].start_min >= 10
