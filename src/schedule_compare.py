"""Before/after comparison of two plans (urgent order, breakdown, priority change, ...)."""
import pandas as pd


def compare_plans(before, after, ignore_orders=()):
    b = before["schedule"].set_index("operation_id")
    a = after["schedule"].set_index("operation_id")
    j = b[["order_id", "op_seq", "machine_code", "start_time", "start_min"]].join(
        a[["machine_code", "start_time", "start_min"]], rsuffix="_after", how="inner")
    j = j[~j.order_id.isin(ignore_orders)]
    moved = j[(j.machine_code != j.machine_code_after) | ((j.start_min - j.start_min_after).abs() > 1)].reset_index()
    bm, am = before["metrics"], after["metrics"]
    return {
        "existing_ops_changed": len(moved), "existing_orders_affected": int(moved.order_id.nunique()) if len(moved) else 0,
        "moved": moved,
        "makespan_before": bm["makespan_calendar_min"], "makespan_after": am["makespan_calendar_min"],
        "tardiness_before": bm["total_tardiness_min"], "tardiness_after": am["total_tardiness_min"],
        "tardy_before": bm["tardy_orders"], "tardy_after": am["tardy_orders"],
        "unscheduled_before": bm["unscheduled_ops"], "unscheduled_after": am["unscheduled_ops"],
    }
