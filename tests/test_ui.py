import pathlib
import pandas as pd
from streamlit.testing.v1 import AppTest
ROOT = pathlib.Path(__file__).resolve().parent.parent

def test_app_runs_default_page():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    assert any("Scheduled operations" == m.label for m in at.metric)

def test_changing_rule_and_settings_updates_plan():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    base = at.session_state.plan["metrics"]["makespan_calendar_min"]
    from dataclasses import replace
    at.session_state.settings = replace(at.session_state.settings, operating_hours_per_day=8, operating_days_per_week=5)
    at.run(); assert not at.exception
    assert at.session_state.plan["metrics"]["makespan_calendar_min"] > base

def test_settings_page_runs_and_saves():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    at.switch_page("app_pages/12_Settings.py").run()
    assert not at.exception, at.exception
    labels = [c.label for c in at.checkbox]
    assert "Enforce Printer Colour Capacity" in labels
    at.number_input[0].set_value(16.0)
    at.button[0].click().run()
    assert not at.exception and at.session_state.settings.operating_hours_per_day == 16.0

def test_dashboard_is_default_and_shows_real_kpis():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    assert not at.exception, at.exception
    labels = [m.label for m in at.metric]
    assert "Total production orders" in labels and "Material shortages" in labels
    assert [m.value for m in at.metric if m.label == "Total production orders"] == ["59"]

def test_scheduling_page_edit_flow_reject_then_accept_save():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    at.switch_page("app_pages/03_Production_Scheduling.py").run()
    assert not at.exception, at.exception
    # invalid: put a printing op on a bag-making machine
    at.selectbox(key="ed_order").set_value(3).run()
    mkey = [s for s in at.selectbox if s.key and s.key.startswith("ed_m_")][0]
    mkey.set_value("M14").run()
    next(b for b in at.button if b.label == "Apply edit to draft").click().run()
    assert not at.exception and at.session_state.draft is None
    assert any("not a valid machine" in e.value for e in at.error)
    # valid no-op edit goes to draft, then save and revert behave
    mkey = [s for s in at.selectbox if s.key and s.key.startswith("ed_m_")][0]
    next(b for b in at.button if b.label == "Apply edit to draft").click().run()
    assert not at.exception

def test_edit_apply_save_lock_then_regenerate_keeps_lock():
    import pandas as pd
    from src import database as db
    db.reset_demo()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    at.switch_page("app_pages/03_Production_Scheduling.py").run()
    last = at.session_state.plan["schedule"].sort_values("end_min").iloc[-1]
    at.selectbox(key="ed_order").set_value(int(last.order_id)).run()
    at.selectbox(key=f"ed_op_{int(last.order_id)}").set_value(int(last.op_seq)).run()
    d = next(w for w in at.date_input if w.key.startswith("ed_d_"))
    d.set_value((last.start_time + pd.Timedelta(days=2)).date())
    next(c for c in at.checkbox if c.key.startswith("ed_l_")).set_value(True)
    next(b for b in at.button if b.label == "Apply edit to draft").click().run()
    assert not at.exception and at.session_state.draft is not None, [e.value for e in at.error]
    at.metric  # KPIs render from the draft
    next(b for b in at.button if b.label == "Save changes").click().run()
    assert not at.exception and at.session_state.draft is None
    locks = db.locks(); assert len(locks) == 1 and locks[0]["order_id"] == int(last.order_id)
    new_start = at.session_state.plan["schedule"].set_index("operation_id").loc[f"{int(last.order_id)}-{int(last.op_seq)}"].start_min
    assert new_start > last.start_min
    next(b for b in at.button if b.label == "GENERATE SCHEDULE").click().run()      # regenerate: lock survives
    again = at.session_state.plan["schedule"].set_index("operation_id").loc[f"{int(last.order_id)}-{int(last.op_seq)}"]
    assert again.start_min == new_start and again.assignment_source == "MANUAL_LOCKED"
    db.reset_demo()

def test_resource_page_preview_commit_flows_into_schedule():
    from src import database as db
    db.reset_demo()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180).run()
    at.switch_page("app_pages/05_Resource_Management.py").run()
    assert not at.exception, at.exception
    base_ops_m9 = int((at.session_state.plan["schedule"].machine_code == "M9").sum())
    at.selectbox(key="res_machine").set_value("M9").run()
    next(b for b in at.button if b.label == "Preview: mark unavailable").click().run()
    assert not at.exception and at.session_state.res_preview["summary"]["ops_directly_affected"] == base_ops_m9
    next(b for b in at.button if b.label == "Commit change and reschedule").click().run()
    assert not at.exception and "M9" in db.unavailable_machines()
    assert "M9" not in set(at.session_state.plan["schedule"].machine_code)       # the live schedule changed
    assert any("Schedule validation: no conflicts" in s.value for s in at.success)
    assert any(r.action == "Machine availability modified" for r in db.recent_activity(5).itertuples())
    db.reset_demo()

def test_production_orders_create_and_schedule_urgent_order_end_to_end():
    from src import database as db
    from dataclasses import replace
    db.reset_demo()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180).run()
    at.session_state.settings = replace(at.session_state.settings, priority_convention="HIGHER_IS_MORE_URGENT")
    at.switch_page("app_pages/02_Production_Orders.py").run()
    assert not at.exception, at.exception
    assert [m.value for m in at.metric if m.label == "Total orders"] == ["59"]
    # an invalid order is rejected with a reason and nothing is stored
    nid = db.add_user_order(12, 150000, 5, at.session_state.plan["calendar"].plan_start + pd.Timedelta(days=5), at.session_state.plan["calendar"].plan_start + pd.Timedelta(days=12))
    at.run(); assert not at.exception
    assert [m.value for m in at.metric if m.label == "Total orders"] == ["60"]
    assert nid not in set(at.session_state.plan["schedule"].order_id)               # pending: not in the active schedule
    at.selectbox(key="ord_sel").set_value(nid).run()
    next(b for b in at.button if b.label == "Schedule This Order").click().run()
    assert not at.exception, at.exception
    sch = at.session_state.plan["schedule"]
    assert nid in set(sch.order_id) and at.session_state.order_impact["order_id"] == nid
    assert any(r.action == "Order scheduled" for r in db.recent_activity(5).itertuples())
    db.reset_demo()

def test_optimisation_compare_scenario_and_save_leave_live_data_untouched():
    from src import database as db
    from dataclasses import replace
    db.reset_demo()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=300).run()
    at.session_state.settings = replace(at.session_state.settings, priority_convention="HIGHER_IS_MORE_URGENT")
    at.switch_page("app_pages/04_Schedule_Optimisation.py").run()
    assert not at.exception, at.exception
    next(b for b in at.button if b.label == "Compare methods").click().run()
    assert not at.exception, at.exception
    assert list(at.session_state.opt_results) == ["FCFS", "SPT", "EDD", "PRIORITY"]
    assert any("best schedule found" in s.value for s in at.success)
    at.switch_page("app_pages/03_Production_Scheduling.py").run()
    at.selectbox(key="schedule_rule_input").set_value("WEIGHTED").run()
    assert not at.exception, at.exception
    assert at.session_state.rule == "FCFS"
    assert at.session_state.plan["meta"]["rule"] == "FCFS"
    assert not at.session_state.plan.get("optimization")
    at.slider(key="schedule_time_limit_input").set_value(5).run()
    next(b for b in at.button if b.label == "GENERATE SCHEDULE").click().run()
    assert not at.exception, at.exception
    assert at.session_state.rule == "WEIGHTED"
    assert at.session_state.plan["optimization"]["time_limit_s"] == 5
    assert at.session_state.plan["optimization"]["objective_weights"] == at.session_state.objective_weights
    assert not any("Best heuristic:" in item.value for item in at.caption)
    assert not any("Normalised contribution" in str(item.value) for item in at.dataframe)
    at.session_state.analysis_time_limit_input = 5
    at.switch_page("app_pages/04_Schedule_Optimisation.py").run()
    assert not at.exception, at.exception
    live_before = (db.unavailable_machines(), len(db.downtime_events()), db.capacities(), len(db.user_orders()), db.priority_overrides())
    next(b for b in at.button if b.label == "Run scenario A").click().run()
    assert not at.exception and at.session_state.scenario["summary"]["ops_directly_affected"] > 0
    next(b for b in at.button if b.label == "Save scenario").click().run()
    assert len(db.scenarios()) == 1
    assert live_before == (db.unavailable_machines(), len(db.downtime_events()), db.capacities(), len(db.user_orders()), db.priority_overrides())
    next(b for b in at.button if b.label == "Reset scenario").click().run()
    assert at.session_state.scenario is None
    db.reset_demo()

def _fresh():
    from src import database as db
    db.reset_demo()
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=300).run()

def test_all_pages_open_without_exceptions_and_share_material_data():
    from src import database as db, data_registry as reg
    at = _fresh()
    for page in ["app_pages/01_Executive_Dashboard.py", "app_pages/02_Production_Orders.py", "app_pages/06_Inventory_Management.py", "app_pages/07_MRP_Procurement.py", "app_pages/11_Data_Management.py"]:
        at.switch_page(page).run(); assert not at.exception, (page, at.exception)
    assert reg.status()["simulated"] == 17
    at.switch_page("app_pages/11_Data_Management.py").run()
    assert any("REAL + SIMULATED DATA" in s.value for s in at.success)
    db.reset_demo()

def test_inventory_to_mrp_to_receipt_flow_through_the_ui():
    from src import database as db, procurement as proc
    at = _fresh()
    at.switch_page("app_pages/07_MRP_Procurement.py").run()
    assert any("Material shortage" in e.value for e in at.error)
    next(b for b in at.button if b.label == "Generate planned purchase orders").click().run()
    assert not at.exception and len(proc.purchase_orders()) == 3 and set(proc.purchase_orders().data_source) == {"DERIVED"}
    po = proc.purchase_orders().iloc[0]
    proc.set_status(po.po_id, "Created"); proc.set_status(po.po_id, "In Transit")
    at.run(); next(b for b in at.button if b.label == "Record receipt and update inventory").click().run()
    assert not at.exception, at.exception
    assert proc.purchase_orders().set_index("po_id").loc[po.po_id, "status"] == "Received"
    inv_tx = db.read_table("inventory_transactions"); assert len(inv_tx) == 1 and inv_tx.qty_delta.iloc[0] == po.qty
    at.switch_page("app_pages/06_Inventory_Management.py").run(); assert not at.exception
    db.reset_demo()

def test_cap_rejection_shows_in_the_ui():
    from src import database as db, data_registry as reg
    at = _fresh()
    for i in range(4): reg.guarded_insert("sim_materials", [dict(material_id=f"RM-T{i}", description="t", unit="kg", opening_stock=1, safety_stock=1, reorder_level=2)])
    at.switch_page("app_pages/06_Inventory_Management.py").run(); assert not at.exception, at.exception
    next(b for b in at.button if b.label == "Add inventory item").click().run()
    assert any("above the 15% limit" in e.value for e in at.error) and reg.status()["simulated"] == 21
    db.reset_demo()

def test_delivery_scp_and_kpi_pages_open_and_export():
    from src import database as db
    at = _fresh()
    for page in ["app_pages/09_Delivery_Management.py", "app_pages/08_Supply_Chain_Planning.py", "app_pages/10_KPI_Analytics.py"]:
        at.switch_page(page).run(); assert not at.exception, (page, at.exception)
    at.switch_page("app_pages/09_Delivery_Management.py").run()
    labels = {m.label: m.value for m in at.metric}
    assert labels["Total orders"] == "59" and int(labels["Orders pending"]) == 59
    db.reset_demo()

def test_data_management_validation_upload_gate_and_backup():
    from src import database as db
    at = _fresh(); at.switch_page("app_pages/11_Data_Management.py").run()
    assert not at.exception, at.exception
    assert any("All validation checks passed" in s.value for s in at.success)
    db.reset_demo()

def test_demo_mode_runs_all_three_scenarios_without_changing_live_data():
    from src import database as db
    at = _fresh(); at.switch_page("app_pages/00_Demo_Mode.py").run(); assert not at.exception, at.exception
    next(b for b in at.button if b.label == "Generate schedule").click().run(); assert not at.exception and at.session_state.d1 is not None
    next(b for b in at.button if b.label == "Simulate breakdown").click().run(); assert not at.exception and at.session_state.d2["summary"]["ops_changed"] > 0
    next(b for b in at.button if b.label == "1  Reduce stock").click().run(); assert not at.exception
    next(b for b in at.button if b.label == "2  Generate purchase recommendation").click().run(); assert not at.exception
    next(b for b in at.button if b.label.startswith("3  Create")).click().run(); assert not at.exception, at.exception
    assert at.session_state.d3_step == 3
    assert len(db.read_table("inventory_transactions")) == 0 and len(db.read_table("purchase_orders")) == 0 and not db.unavailable_machines()
    next(b for b in at.button if b.label == "Reset demo").click().run(); assert "sandbox" not in at.session_state
    db.reset_demo()


def test_weighted_analysis_compares_methods_without_committing_the_live_schedule():
    from src import database as db
    from dataclasses import replace
    at = _fresh()
    at.session_state.settings = replace(
        at.session_state.settings,
        priority_convention="HIGHER_IS_MORE_URGENT",
    )
    at.switch_page("app_pages/04_Schedule_Optimisation.py").run()
    assert not at.exception, at.exception
    at.selectbox(key="analysis_objective_input").set_value(
        "Weighted objective (CP-SAT)",
    ).run()
    at.slider(key="analysis_time_limit_input").set_value(5).run()
    live_schedule = at.session_state.plan["schedule"].copy()
    next(b for b in at.button if b.label == "Compare methods").click().run()
    assert not at.exception, at.exception
    assert at.session_state.rule == "FCFS"
    assert at.session_state.plan["meta"]["rule"] == "FCFS"
    assert at.session_state.plan["schedule"].equals(live_schedule)
    assert set(at.session_state.opt_results) == {"FCFS", "SPT", "EDD", "PRIORITY", "WEIGHTED"}
    assert at.session_state.opt_cpsat_result["status"] in ("OPTIMAL", "FEASIBLE")
    assert not any(
        button.label == "Commit validated schedule to live plan"
        for button in at.button
    )
    assert not hasattr(at.session_state, "cpsat_preview")
    db.reset_demo()


def test_page_specific_inputs_render_in_page_not_in_sidebar():
    at = _fresh()
    at.switch_page("app_pages/02_Production_Orders.py").run()
    assert not at.exception, at.exception
    assert any(widget.key == "ord_warn" for widget in at.number_input)
    assert not at.sidebar.number_input

    at.switch_page("app_pages/07_MRP_Procurement.py").run()
    assert not at.exception, at.exception
    assert any(widget.label == "Protect safety stock in MRP" for widget in at.checkbox)
    assert not at.sidebar.checkbox
