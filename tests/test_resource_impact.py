import pandas as pd
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.planning import run_plan
from src.resource_impact import impact_preview, apply_change
from src.schedule_validation import validate_schedule

RAW = load_raw()
S = PlanningSettings(priority_convention="HIGHER_IS_MORE_URGENT")
EMPTY = {"downtime_events": pd.DataFrame(columns=["id", "machine_code", "start", "end", "reason"]).astype({"start": "datetime64[ns]", "end": "datetime64[ns]"}),
         "unavailable": set(), "locked": [], "priority_overrides": {}, "capacity": {}, "weights": None}

def base():
    p = run_plan(RAW, S, "FCFS", **EMPTY); p["inputs"] = EMPTY; return p

BASE = base()
PS = BASE["calendar"].plan_start

def test_downtime_feeds_scheduler_no_operation_runs_inside_it():
    ev = pd.DataFrame([{"id": 1, "machine_code": "M9", "start": PS + pd.Timedelta(days=3), "end": PS + pd.Timedelta(days=30), "reason": "test"}])
    p = run_plan(RAW, S, "FCFS", **{**EMPTY, "downtime_events": ev})
    a, b = p["calendar"].to_op(ev.start[0]), p["calendar"].to_op(ev.end[0])
    on = p["schedule"][p["schedule"].machine_code == "M9"]
    assert not ((on.start_min < b) & (on.end_min > a)).any()
    assert validate_schedule(p["schedule"], p["ops"], p["orders"], p["calendar"], downtime=p["downtime_op"]) == []
    assert p["metrics"]["capacity"].set_index("machine_code").loc["M9", "downtime_min"] == (b - a)

def test_overlapping_breakdowns_not_double_counted():
    ev = pd.DataFrame([{"id": 1, "machine_code": "M9", "start": PS, "end": PS + pd.Timedelta(days=2), "reason": ""},
                       {"id": 2, "machine_code": "M9", "start": PS + pd.Timedelta(days=1), "end": PS + pd.Timedelta(days=3), "reason": ""}])
    p = run_plan(RAW, S, "FCFS", **{**EMPTY, "downtime_events": ev})
    assert p["metrics"]["capacity"].set_index("machine_code").loc["M9", "downtime_min"] == 3 * 1440

def test_unavailable_machine_reassigns_where_feasible():
    r = impact_preview(RAW, S, BASE, {"type": "unavailable", "machine": "M9", "value": True}, "FCFS")
    s = r["summary"]; sc = r["scenario"]["schedule"]
    assert "M9" not in set(sc.machine_code) and s["ops_directly_affected"] > 0
    assert r["table"].loc[r["table"].directly_affected, "result"].str.startswith("Reassigned").all()
    assert s["unscheduled_after"] == 0

def test_last_machine_of_a_process_down_reports_unscheduled():
    inp = apply_change(EMPTY, {"type": "unavailable", "machine": "M14", "value": True})
    inp = apply_change(inp, {"type": "unavailable", "machine": "M15", "value": True})
    p = run_plan(RAW, S, "FCFS", **inp)
    u = p["unscheduled"]
    assert not u.empty and set(u.process_code[u.reason.str.startswith("No feasible")]) == {"P5"}
    assert p["metrics"]["unscheduled_ops"] == len(u) and p["metrics"]["incomplete_orders"] > 0

def test_forced_machine_down_reports_colour_constrained_orders_unscheduled():
    r = impact_preview(RAW, S, BASE, {"type": "unavailable", "machine": "M3", "value": True}, "FCFS")
    assert r["summary"]["unscheduled_after"] > 0
    assert (r["unscheduled"].reason.str.contains("printer colour capacity")).any()

def test_breakdown_preview_has_deltas_and_does_not_change_base():
    before = BASE["schedule"].copy()
    ch = {"type": "downtime", "machine": "M3", "start": PS + pd.Timedelta(days=5), "end": PS + pd.Timedelta(days=15)}
    r = impact_preview(RAW, S, BASE, ch, "FCFS")
    assert r["summary"]["makespan_after"] >= r["summary"]["makespan_before"] and r["summary"]["ops_changed"] > 0
    assert BASE["schedule"].equals(before)

def test_no_effect_change_reports_zero_moves():
    r = impact_preview(RAW, S, BASE, {"type": "downtime", "machine": "M1", "start": PS + pd.Timedelta(days=400), "end": PS + pd.Timedelta(days=401)}, "FCFS")
    assert r["summary"]["ops_changed"] == 0

def test_capacity_reduction_lengthens_durations_and_load():
    r = impact_preview(RAW, S, BASE, {"type": "capacity", "machine": "M9", "hours": 12, "pct": 80}, "FCFS")
    d0 = BASE["ops"].set_index(["order_id", "op_seq", "machine_code"]).duration_minutes
    d1 = r["scenario"]["ops"].set_index(["order_id", "op_seq", "machine_code"]).duration_minutes
    k = [i for i in d0.index if i[2] == "M9"][0]
    assert abs(d1[k] / d0[k] - 1) > 0.1 and (d1[[i for i in d1.index if i[2] != "M9"]] == d0[[i for i in d0.index if i[2] != "M9"]]).all()
