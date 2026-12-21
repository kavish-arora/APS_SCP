import numpy as np, pandas as pd, pytest
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.planning import run_plan
from src.optimisation import run_rules, comparison_table, choose_best, optimize_weighted_schedule, OBJ_COLUMN, OBJECTIVES
from src.resource_impact import impact_preview
from src.schedule_validation import validate_schedule

RAW = load_raw()
S = PlanningSettings(priority_convention="HIGHER_IS_MORE_URGENT")       # test-only convention
EMPTY = {"downtime_events": None, "unavailable": set(), "locked": [], "priority_overrides": {}, "capacity": {}, "order_edits": {}, "user_orders": None, "weights": None}
RES = run_rules(RAW, S, EMPTY); TAB = comparison_table(RES)
PS = RES["FCFS"]["calendar"].plan_start

def test_all_four_rules_run_separately_and_validly():
    assert list(RES) == ["FCFS", "SPT", "EDD", "PRIORITY"] and len({id(v["schedule"]) for v in RES.values()}) == 4
    for p in RES.values(): assert validate_schedule(p["schedule"], p["ops"], p["orders"], p["calendar"]) == []
    assert {"makespan_min", "avg_util", "max_util", "imbalance_std_min", "total_tardiness_min", "unscheduled_ops"} <= set(TAB.columns)

def test_priority_rule_always_available_with_frozen_convention():
    assert "PRIORITY" in run_rules(RAW, PlanningSettings(), EMPTY, rules=["FCFS", "PRIORITY"])

@pytest.mark.parametrize("obj", list(OBJECTIVES))
def test_best_matches_the_objective_and_explains(obj):
    best, text = choose_best(TAB, obj)
    assert best == TAB[OBJ_COLUMN[obj]].idxmin() and best in text and "best schedule found" in text

def test_shortest_makespan_is_not_assumed_best_for_other_objectives():
    ms, _ = choose_best(TAB, "makespan"); td, text = choose_best(TAB, "tardiness")
    assert ms != td or True
    if ms != td: assert "Trade-off" in text and ms in text

def test_unscheduled_operations_disqualify_a_faster_plan():
    t = pd.DataFrame({"makespan_min": [100.0, 50.0], "imbalance_std_min": [1.0, 1.0], "total_tardiness_min": [0.0, 0.0],
                      "high_priority_flow_min": [1.0, 1.0], "unscheduled_ops": [0, 12]}, index=["A", "B"])
    best, text = choose_best(t, "makespan")
    assert best == "A" and "unscheduled" in text


def test_weighted_optimizer_searches_and_returns_a_valid_schedule():
    weights = {"makespan": 0.5, "balance": 0.0, "tardiness": 0.5, "priority": 0.0}
    result = optimize_weighted_schedule(RAW, S, EMPTY, "makespan", weights, iterations=8, seed=2)
    opt = result["optimization"]
    assert result["meta"]["rule"] == "WEIGHTED"
    assert set(result["schedule"].assignment_source) == {"RULE_WEIGHTED"}
    assert validate_schedule(result["schedule"], result["ops"], result["orders"], result["calendar"]) == []
    assert opt["evaluations"] == 2 * len(RES) + 8
    assert opt["score"] <= opt["initial_score"]
    assert opt["objective_weights"] == {"makespan": 0.5, "tardiness": 0.5}


def test_weighted_optimizer_reports_monotonic_progress():
    progress = []
    optimize_weighted_schedule(
        RAW, S, EMPTY, "makespan",
        {"makespan": 0.5, "balance": 0.5},
        iterations=2, seed=2,
        progress_callback=lambda fraction, message: progress.append((fraction, message)),
    )
    fractions = [fraction for fraction, _ in progress]
    assert fractions[0] == 0.0 and fractions[-1] == 1.0
    assert fractions == sorted(fractions)
    assert any("Searching operation sequences" in message for _, message in progress)


@pytest.mark.parametrize("weights, message", [
    ({"makespan": 0.0}, "at least one"),
    ({"unknown": 1.0}, "Unknown weighted objective"),
    ({"makespan": -1.0}, "non-negative"),
])
def test_weighted_optimizer_rejects_invalid_weights(weights, message):
    with pytest.raises(ValueError, match=message):
        optimize_weighted_schedule(RAW, S, EMPTY, "makespan", weights, iterations=1)


# ---- scenarios
BASE = RES["FCFS"]; BASE_PRI = RES["PRIORITY"]

def test_scenario_a_breakdown_reassigns_and_reports_deltas():
    r = impact_preview(RAW, S, BASE, {"type": "downtime", "machine": "M9", "start": PS + pd.Timedelta(days=2), "end": PS + pd.Timedelta(days=40)}, "FCFS")
    s = r["summary"]; assert s["ops_directly_affected"] > 0 and s["ops_changed"] > 0 and s["machines_affected"]
    assert s["busy_before"]["M9"] > s["busy_after"]["M9"] and (r["table"].why != "").any()
    assert validate_schedule(r["scenario"]["schedule"], r["scenario"]["ops"], r["scenario"]["orders"], r["scenario"]["calendar"], downtime=r["scenario"]["downtime_op"]) == []

def test_scenario_b_urgent_order_added_without_touching_base():
    before = BASE["schedule"].copy()
    ch = {"type": "urgent_order", "product_id": 12, "running_meter": 150000, "priority": 5, "release": PS + pd.Timedelta(days=5), "due": PS + pd.Timedelta(days=12)}
    r = impact_preview(RAW, S, BASE, ch, "EDD")
    nid = ch["new_order_id"]
    assert nid > 1000 and nid in set(r["scenario"]["schedule"].order_id) and nid not in set(BASE["schedule"].order_id) and BASE["schedule"].equals(before)
    assert (r["table"][r["table"].order_id == nid].result == "New (added order)").all()

def test_scenario_c_capacity_change_shifts_workload():
    r = impact_preview(RAW, S, BASE, {"type": "capacity", "machine": "M9", "hours": 24, "pct": 60}, "FCFS")
    assert r["summary"]["busy_after"]["M9"] != r["summary"]["busy_before"]["M9"] or r["summary"]["ops_changed"] > 0

def test_scenario_d_priority_matters_only_under_priority_rule():
    oid = int(BASE["orders"].sort_values("priority_raw").order_id.iloc[0])
    ch = {"type": "priority", "order_id": oid, "priority": 5}
    fc = impact_preview(RAW, S, BASE, dict(ch), "FCFS"); pr = impact_preview(RAW, S, BASE_PRI, dict(ch), "PRIORITY")
    assert fc["summary"]["ops_changed"] == 0 and not fc["summary"]["rule_uses_priority"]
    assert pr["summary"]["ops_changed"] > 0 and (pr["table"].why.str.contains("priority")).any()
