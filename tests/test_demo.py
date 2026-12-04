import pandas as pd
from src import demo, database as db, procurement as proc
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.planning import run_plan
from src.resource_impact import impact_preview

RAW = load_raw(); S = PlanningSettings()

def test_demo1_schedules_only_selected_orders_in_memory():
    p = demo.demo1_plan(RAW, S, "EDD", [1, 2, 3, 4, 5])
    assert set(p["schedule"].order_id) == {1, 2, 3, 4, 5} and p["unscheduled"].empty and p["metrics"]["makespan_calendar_min"] > 0

def test_demo2_breakdown_reassigns(tmpdb):
    base = run_plan(RAW, S, "FCFS"); base["inputs"] = {"downtime_events": None, "unavailable": set(), "locked": [], "priority_overrides": {}, "capacity": {}, "order_edits": {}, "user_orders": None, "weights": None}
    s0 = base["calendar"].plan_start + pd.Timedelta(days=5)
    r = impact_preview(RAW, S, base, {"type": "downtime", "machine": "M10", "start": s0, "end": s0 + pd.Timedelta(days=10)}, "FCFS")
    assert r["summary"]["ops_directly_affected"] > 0 and r["summary"]["ops_changed"] > 0

def test_demo3_runs_on_sandbox_and_never_touches_live_db(tmpdb):
    live_before = (len(db.read_table("inventory_transactions")), len(db.read_table("purchase_orders")))
    plan = run_plan(RAW, S, "FCFS"); sb = demo.make_sandbox()
    demo.sandbox_reduce_stock("RM-PET", 20000, sb)
    mv = demo.sandbox_materials(RAW, plan, sb); assert mv["summary"].set_index("material_id").loc["RM-PET", "status"] == "Shortage"
    assert demo.sandbox_generate_po(mv, sb) >= 1
    po = proc.purchase_orders(sb).query("material_id == 'RM-PET'").iloc[0]
    demo.sandbox_receive(po.po_id, sb, mv["as_of"])
    after = demo.sandbox_materials(RAW, plan, sb)
    assert after["stock"].set_index("material_id").loc["RM-PET", "on_hand"] == 20000 + po.qty
    assert (len(db.read_table("inventory_transactions")), len(db.read_table("purchase_orders"))) == live_before
    demo.drop_sandbox(sb)
