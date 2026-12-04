import pandas as pd, pytest
from dataclasses import replace
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.planning import run_plan, recompute_metrics
from src.schedule_validation import validate_edit, apply_edit, validate_schedule

RAW = load_raw()
S = PlanningSettings(priority_convention="HIGHER_IS_MORE_URGENT")
PLAN = run_plan(RAW, S, "FCFS")
SCH, OPS, ORD, CAL = PLAN["schedule"], PLAN["ops"], PLAN["orders"], PLAN["calendar"]

def edit(oid, seq, machine, start_op, plan=PLAN, sch=SCH, down=None, un=None):
    return validate_edit(sch, plan["ops"], plan["orders"], plan["calendar"], oid, seq, machine,
                         plan["calendar"].to_cal(start_op, "start"), down if down is not None else plan["downtime_op"], un or plan["unavailable"])

def pick(proc, n=0):
    return SCH[SCH.process_code == proc].sort_values("start_min").iloc[n]

def test_unchanged_assignment_is_valid():
    r = pick("P4", 3)
    reasons, prop = edit(r.order_id, r.op_seq, r.machine_code, r.start_min)
    assert reasons == [] and prop["duration_min"] > 0

def test_invalid_machine_rejected_with_reason():
    r = pick("P1")
    reasons, _ = edit(r.order_id, r.op_seq, "M14", r.start_min)          # bag-making machine for printing
    assert any("not a valid machine for process P1" in x for x in reasons)

def test_colour_capacity_violation_rejected():
    prints = SCH[(SCH.process_code == "P1") & (SCH.machine_code == "M3")]
    forced = OPS[(OPS.process_code == "P1") & (OPS.machine_code == "M1") & ~OPS.feasible].order_id.unique()
    r = prints[prints.order_id.isin(forced)].iloc[0]
    reasons, _ = edit(r.order_id, r.op_seq, "M1", r.start_min + 1e6)
    assert any("printer colour capacity" in x for x in reasons)

def test_overlap_rejected_naming_the_conflict():
    m3 = SCH[SCH.machine_code == "M3"].sort_values("start_min")
    a, b = m3.iloc[1], m3.iloc[2]
    reasons, _ = edit(b.order_id, b.op_seq, "M3", a.start_min + 1)
    assert any(f"Overlap on M3 with order {a.order_id}" in x for x in reasons)

def test_precedence_rejected_both_directions():
    two = SCH[SCH.op_seq == 2].sort_values("start_min").iloc[5]
    reasons, _ = edit(two.order_id, 2, two.machine_code, 0)
    assert any("Precedence" in x or "release" in x for x in reasons)
    one = SCH[(SCH.order_id == two.order_id) & (SCH.op_seq == 1)].iloc[0]
    later, _ = edit(one.order_id, 1, one.machine_code, two.start_min + 5000)
    assert any("would end" in x and "starts" in x for x in later)

def test_before_planning_start_and_release_rejected():
    r = pick("P1")
    reasons, _ = edit(r.order_id, r.op_seq, r.machine_code, -500)
    assert any("before the planning start" in x for x in reasons)

def test_unavailable_machine_and_downtime_rejected():
    r = pick("P4", 2)
    assert any("unavailable" in x for x in edit(r.order_id, r.op_seq, "M9", r.start_min + 10**6, un={"M9"})[0])
    far = SCH.end_min.max() + 5000
    reasons, _ = edit(r.order_id, r.op_seq, "M9", far, down={"M9": [(far - 100, far + 100)]})
    assert any("is down from" in x for x in reasons)

def test_outside_operating_hours_rejected():
    s8 = replace(S, operating_hours_per_day=8, operating_days_per_week=5)
    p = run_plan(RAW, s8, "FCFS"); r = p["schedule"][p["schedule"].op_seq == 1].iloc[3]
    ts = p["calendar"].to_cal(r.start_min, "start").normalize() + pd.Timedelta(hours=20)
    reasons, _ = validate_edit(p["schedule"], p["ops"], p["orders"], p["calendar"], r.order_id, 1, r.machine_code, ts)
    assert any("outside operating hours" in x for x in reasons)

def test_valid_edit_applies_and_keeps_schedule_consistent():
    last = SCH.sort_values("end_min").iloc[-1]                          # last op overall: moving it later cannot collide
    new_start = last.start_min + 600
    reasons, prop = edit(last.order_id, last.op_seq, last.machine_code, new_start)
    assert reasons == []
    new = apply_edit(SCH, CAL, prop, locked=True, horizon_minutes=PLAN["horizon_op"])
    assert validate_schedule(new, OPS, ORD, CAL) == []
    row = new[(new.order_id == last.order_id) & (new.op_seq == last.op_seq)].iloc[0]
    assert row.start_min == new_start and row.assignment_source == "MANUAL_LOCKED"
    assert recompute_metrics(PLAN, new)["makespan_op_min"] > PLAN["metrics"]["makespan_op_min"]
    assert not SCH.equals(new)                                            # input untouched

def test_priority_override_changes_assigned_not_raw_and_affects_plan():
    oid = ORD.sort_values("priority_raw").order_id.iloc[0]
    base = run_plan(RAW, S, "PRIORITY")
    new = run_plan(RAW, S, "PRIORITY", priority_overrides={oid: 5})
    o = new["orders"].set_index("order_id")
    assert o.loc[oid, "priority_assigned"] == 5 and o.loc[oid, "priority_raw"] == ORD.set_index("order_id").loc[oid, "priority_raw"]
    f = lambda p: p["schedule"][p["schedule"].order_id == oid].end_min.max()
    assert f(new) < f(base)
