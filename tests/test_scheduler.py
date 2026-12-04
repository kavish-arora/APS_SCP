import pytest, pandas as pd
from src.data_loader import load_raw
from src.preprocessing import build_all, build_operations
from src.scheduler import schedule
from src.scheduling_rules import RULES
from src.schedule_validation import validate_schedule

RAW = load_raw()
T = build_all(RAW, "HIGHER_IS_MORE_URGENT")      # convention chosen only to exercise the priority rule in tests
ORD, OPS = T["orders"], T["operations"]
PS = ORD.release_date.min()

@pytest.mark.parametrize("rule", RULES)
def test_each_rule_valid(rule):
    r = schedule(OPS, ORD, PS, rule=rule)
    assert len(r["schedule"]) == len(OPS.drop_duplicates(["order_id", "op_seq"])) and r["unscheduled"].empty
    assert validate_schedule(r["schedule"], OPS, ORD, PS) == []

def test_priority_rule_requires_convention():
    t = build_all(RAW)
    with pytest.raises(ValueError):
        schedule(t["operations"], t["orders"], PS, rule="PRIORITY")

def test_rules_differ():
    keys = {tuple(schedule(OPS, ORD, PS, rule=r)["schedule"].sort_values(["machine_code", "start_min"]).operation_id) for r in RULES}
    assert len(keys) > 1

def test_priority_change_affects_schedule():
    base = schedule(OPS, ORD, PS, rule="PRIORITY")["schedule"]
    o2 = ORD.copy(); idx = o2.priority_raw.idxmin(); oid = o2.loc[idx, "order_id"]
    o2.loc[idx, ["priority_raw", "urgency_rank"]] = [5, 1]
    new = schedule(OPS, o2, PS, rule="PRIORITY")["schedule"]
    f = lambda s: s[s.order_id == oid].end_min.max()
    assert f(new) < f(base)

def test_downtime_respected_and_unavailable_reassigned():
    dt = {"M3": [(0, 20000)]}
    r = schedule(OPS, ORD, PS, rule="FCFS", downtime=dt, unavailable={"M1"})
    assert validate_schedule(r["schedule"], OPS, ORD, PS, unavailable={"M1"}, downtime=dt) == []
    assert "M1" not in set(r["schedule"].machine_code)

def test_all_machines_of_process_unavailable_reports_unscheduled():
    r = schedule(OPS, ORD, PS, rule="FCFS", unavailable={"M14", "M15"})
    u = r["unscheduled"]
    assert not u.empty and (u.process_code.isin(["P5"]) | (u.reason == "Predecessor operation unscheduled")).all()
    assert validate_schedule(r["schedule"], OPS, ORD, PS, unavailable={"M14", "M15"}) == []

def test_locked_assignment_preserved_and_bad_lock_rejected():
    base = schedule(OPS, ORD, PS, rule="FCFS")["schedule"]
    row = base[base.op_seq == 1].iloc[0]
    lk = [{"order_id": row.order_id, "op_seq": 1, "machine_code": row.machine_code, "start_min": row.start_min + 500}]
    r = schedule(OPS, ORD, PS, rule="FCFS", locked=lk)
    got = r["schedule"].set_index("operation_id").loc[f"{row.order_id}-1"]
    assert got.start_min == row.start_min + 500 and got.assignment_source == "MANUAL_LOCKED"
    assert validate_schedule(r["schedule"], OPS, ORD, PS) == []
    bad = schedule(OPS, ORD, PS, rule="FCFS", locked=[{"order_id": row.order_id, "op_seq": 1, "machine_code": "M14", "start_min": 0}])
    assert len(bad["rejected_locks"]) == 1
