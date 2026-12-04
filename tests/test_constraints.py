import numpy as np
from dataclasses import replace
from src.data_loader import load_raw
from src.preprocessing import build_all, build_operations
from src.settings import PlanningSettings
from src.constraint_analysis import capacity_report, compare_on_off

RAW = load_raw()
S = PlanningSettings(priority_convention="HIGHER_IS_MORE_URGENT")   # convention only to exercise priority-dependent code
T = build_all(RAW, S.priority_convention)

def _ops(machines=None, flag=True):
    return build_operations(T["orders"], T["products"], RAW["routing"], machines if machines is not None else RAW["machine"],
                            T["machine_process_map"], True, flag)

def test_on_blocks_low_capacity_printers():
    ops = _ops(); p = ops[ops.process_code == "P1"].merge(T["orders"][["order_id", "product_id"]]).merge(
        T["products"][["product_id", "colors"]])
    cap = RAW["machine"].set_index("Code").Color
    assert (p.feasible == (p.machine_code.map(cap) >= p.colors)).all()

def test_off_ignores_constraint():
    ops = _ops(flag=False)
    assert ops.feasible.all() and set(ops[ops.process_code == "P1"].colour_rule) == {"NOT_APPLIED_OFF"}

def test_missing_color_is_not_zero_or_unlimited_assumption():
    m = RAW["machine"].copy(); m.loc[m.Code == "M2", "Color"] = np.nan
    ops = _ops(m); m2 = ops[(ops.machine_code == "M2") & (ops.process_code == "P1")]
    assert set(m2.colour_rule) == {"NOT_APPLIED_NO_VALID_COLOR"}
    assert ops[ops.process_code != "P1"].colour_rule.eq("N/A").all()

def test_capacity_report_figures_24x7_61_days():
    rep = capacity_report(RAW, S)
    f = rep["forced"]; assert list(f) == ["M3"] and f["M3"]["n_orders"] == 35
    assert round(f["M3"]["run_min"] / 60) == 2299 and rep["available_min_per_machine"] == 61 * 24 * 60
    assert round(f["M3"]["deficit_run_min"] / 60) == 835 and rep["ops_with_no_feasible_machine"] == 0
    assert rep["ops_with_excluded_machine"] == 35 and rep["ops_total"] == 237

def test_on_vs_off_comparison_is_labelled_and_on_is_worse():
    c = compare_on_off(RAW, S, "FCFS")
    assert "not a verified feasible production plan" in c["OFF"]["label"]
    assert c["ON"]["metrics"]["total_tardiness_min"] > c["OFF"]["metrics"]["total_tardiness_min"]
    assert c["ON"]["metrics"]["makespan_op_min"] > c["OFF"]["metrics"]["makespan_op_min"]
