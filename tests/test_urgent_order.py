"""Scenario: create an urgent order, schedule it, and verify locks, routing, overlaps, priority behaviour and explanations."""
import pandas as pd
import pytest
from dataclasses import replace
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.planning import run_plan
from src.schedule_validation import validate_schedule
from src.orders import routing_steps, validate_order_fields
from src.schedule_compare import compare_plans

RAW = load_raw()
S = PlanningSettings(priority_convention="HIGHER_IS_MORE_URGENT")      # 5 = most urgent: chosen only for testing
NO_INPUTS = {"downtime_events": None, "unavailable": set(), "locked": [], "priority_overrides": {}, "capacity": {},
             "order_edits": {}, "user_orders": None, "weights": None}
PS = pd.Timestamp(RAW["order"]["InDate"].min())
PRODUCTS = RAW["product"].rename(columns={"No": "product_id", "Routing": "routing_no", "Jumlah Warna": "colors"})
URGENT_ID = 1001


def user_order(product, priority, qty=150000, rel_days=5, due_days=12, include=True, oid=URGENT_ID):
    return pd.DataFrame([{"order_id": oid, "product_id": product, "running_meter": qty, "priority_assigned": priority,
                          "release_date": PS + pd.Timedelta(days=rel_days), "due_date": PS + pd.Timedelta(days=due_days),
                          "status": "Pending", "include_in_schedule": include, "created": "t"}])


def plan(rule="PRIORITY", uo=None, **kw):
    return run_plan(RAW, S, rule, **{**NO_INPUTS, "user_orders": uo, **kw})


def sched_core(p):
    return p["schedule"].drop(columns=["priority_raw", "priority_assigned", "priority_level"]).sort_values("operation_id").reset_index(drop=True)


@pytest.fixture(scope="module")
def locked_baseline():
    """Existing schedule with three locked first operations (printing) on different machines, pushed later than their natural slot.
    First operations have no predecessor, so the locks stay feasible under every dispatching rule."""
    base = plan("FCFS")
    pr = base["schedule"][base["schedule"].op_seq == 1].sort_values("start_min")
    chosen = [pr[pr.machine_code == m].iloc[3] for m in ("M1", "M2", "M3")]
    locks = [{"order_id": int(r.order_id), "op_seq": int(r.op_seq), "machine_code": r.machine_code,
              "start_ts": base["calendar"].to_cal(r.start_min + 300, "start")} for r in chosen]
    return plan("FCFS", locked=locks), locks


# ---- creation rules
def test_new_order_validation_rules():
    mp = plan("FCFS")["tables"]["machine_process_map"]; ok = (12, 150000, 5, PS + pd.Timedelta(days=5), PS + pd.Timedelta(days=12))
    f = lambda *a: validate_order_fields(*a, PRODUCTS, RAW["routing"], mp, PS)
    assert f(*ok) == []
    assert f(999, *ok[1:])                                        # unknown product
    assert any("positive" in e for e in f(12, 0, 5, *ok[3:]))
    assert any("whole number" in e for e in f(12, 1000, 9, *ok[3:]))
    assert any("after the release" in e for e in f(12, 1000, 5, ok[3], ok[3]))
    assert any("before the planning start" in e for e in f(12, 1000, 5, PS - pd.Timedelta(days=1), PS + pd.Timedelta(days=3)))


# ---- the five requested checks, for every dispatching rule
@pytest.mark.parametrize("rule", ["FCFS", "SPT", "EDD", "PRIORITY"])
def test_urgent_order_scheduled_with_locks_routing_and_no_overlaps(rule, locked_baseline):
    _, locks = locked_baseline
    p = plan(rule, uo=user_order(12, 5), locked=locks)
    s = p["schedule"]
    # new order is scheduled and follows the product's routing exactly
    mine = s[s.order_id == URGENT_ID].sort_values("op_seq")
    steps = routing_steps(12, PRODUCTS, RAW["routing"])
    assert mine.process_code.tolist() == steps
    assert (mine.start_min.values[1:] >= mine.end_min.values[:-1] - 1e-6).all()           # precedence
    assert mine.start_min.iloc[0] >= p["calendar"].to_op(PS + pd.Timedelta(days=5)) - 1e-6  # release date
    elig = p["ops"][p["ops"].feasible].set_index(["order_id", "op_seq", "machine_code"]).index
    assert all((URGENT_ID, r.op_seq, r.machine_code) in elig for r in mine.itertuples())    # eligible machines only
    # no machine overlaps and every other hard constraint
    assert validate_schedule(s, p["ops"], p["orders"], p["calendar"]) == []
    # locked operations unchanged
    idx = s.set_index(["order_id", "op_seq"])
    for lk in locks:
        r = idx.loc[(lk["order_id"], lk["op_seq"])]
        assert r.machine_code == lk["machine_code"] and r.start_time == lk["start_ts"] and r.assignment_source == "MANUAL_LOCKED"
    # nothing silently dropped
    assert p["unscheduled"].empty


# ---- priority affects scheduling only through the rules that use it
def test_priority_changes_schedule_only_under_priority_rule(locked_baseline):
    _, locks = locked_baseline
    for rule in ("FCFS", "SPT", "EDD"):
        hi = sched_core(plan(rule, uo=user_order(12, 5), locked=locks)); lo = sched_core(plan(rule, uo=user_order(12, 1), locked=locks))
        pd.testing.assert_frame_equal(hi, lo)                                              # priority-blind rules
    done = lambda p: p["schedule"][p["schedule"].order_id == URGENT_ID].end_min.max()
    hi, lo = plan("PRIORITY", uo=user_order(12, 5), locked=locks), plan("PRIORITY", uo=user_order(12, 1), locked=locks)
    assert done(hi) <= done(lo)                      # with locks the final slitting slot can tie, so never worse
    assert not sched_core(hi).equals(sched_core(lo)) # but the assignments differ
    hi, lo = plan("PRIORITY", uo=user_order(12, 5)), plan("PRIORITY", uo=user_order(12, 1))
    assert done(hi) < done(lo)                       # without locks the urgent order finishes strictly sooner


def test_urgent_order_impact_on_existing_orders_is_reported(locked_baseline):
    base, locks = locked_baseline
    after = plan("FCFS", uo=user_order(12, 5), locked=locks)
    c = compare_plans(base, after, ignore_orders=(URGENT_ID,))
    assert c["makespan_after"] >= c["makespan_before"] and c["existing_ops_changed"] >= 0
    assert set(c["moved"].order_id).isdisjoint({URGENT_ID})


def test_pending_order_not_in_schedule_until_scheduled():
    off = plan("FCFS", uo=user_order(12, 5, include=False))
    assert URGENT_ID not in set(off["schedule"].order_id) and URGENT_ID in set(off["tables"]["orders_all"].order_id)
    on = plan("FCFS", uo=user_order(12, 5, include=True))
    assert URGENT_ID in set(on["schedule"].order_id)


# ---- every unscheduled operation has an explanation
def test_unscheduled_operations_always_have_reasons():
    p = plan("PRIORITY", uo=user_order(18, 5), unavailable={"M3"})          # product 18 has 9 colours: only M3 can print it
    u = p["unscheduled"]
    assert not u.empty and (u.reason.str.len() > 10).all()
    mine = u[u.order_id == URGENT_ID].sort_values("op_seq")
    assert len(mine) == len(routing_steps(18, PRODUCTS, RAW["routing"]))
    assert "printer colour capacity" in mine.reason.iloc[0] and set(mine.reason.iloc[1:]) == {"Predecessor operation unscheduled"}
    assert URGENT_ID not in set(p["schedule"].order_id)
    assert validate_schedule(p["schedule"], p["ops"], p["orders"], p["calendar"], p["unavailable"]) == []
    unscheduled_pairs = set(zip(u.order_id, u.op_seq)); scheduled_pairs = set(zip(p["schedule"].order_id, p["schedule"].op_seq))
    assert unscheduled_pairs.isdisjoint(scheduled_pairs)


def test_lock_that_breaks_precedence_is_reported_not_silently_moved():
    base = plan("FCFS"); r = base["schedule"][base["schedule"].op_seq == 2].iloc[5]
    lk = [{"order_id": int(r.order_id), "op_seq": 2, "machine_code": r.machine_code, "start_ts": PS + pd.Timedelta(hours=1)}]
    p = plan("FCFS", uo=user_order(12, 5), locked=lk)
    u = p["unscheduled"]
    assert (u[(u.order_id == r.order_id) & (u.op_seq == 2)].reason == "Locked start precedes predecessor completion").all()
    assert URGENT_ID in set(p["schedule"].order_id)                                         # the urgent order is unaffected
    assert validate_schedule(p["schedule"], p["ops"], p["orders"], p["calendar"]) == []
