import numpy as np, pandas as pd
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.planning import run_plan
from src.delivery import delivery_table
from src import kpi_report as kr

RAW = load_raw(); PLAN = run_plan(RAW, PlanningSettings(), "EDD"); ORD = PLAN["tables"]["orders_all"]; OC = PLAN["metrics"]["order_completion"]

def test_kpi_consistency_with_schedule():
    m = PLAN["metrics"]; s = PLAN["schedule"]
    assert abs(m["makespan_op_min"] - (s.end_min.max() - s.start_min.min())) < 1e-6
    cap = m["capacity"]; assert abs(cap.busy_min_total.sum() - s.duration_min.sum()) < 1e-6
    assert (cap.utilisation_schedule_window.dropna().between(0, 1.0 + 1e-9)).all()
    assert abs(m["total_tardiness_min"] - OC.tardiness_calendar_min.sum()) < 1e-6
    sk = kr.scheduling_kpis(PLAN, ORD); assert sk["Total tardiness (days)"] * 1440 - m["total_tardiness_min"] < 1e-6 and sk["Average flow time (days)"] > 0

def test_delivery_status_rules():
    D = delivery_table(ORD, OC, None, risk_days=2.0)
    assert len(D) == len(ORD) and set(D.status) <= {"On Track", "At Risk", "Delayed", "Completed"}
    d = D.set_index("order_id"); oc = OC.set_index("order_id")
    assert (d.status[oc.tardy.index[oc.tardy]] == "Delayed").all()
    assert (d.expected_delay_min.dropna() >= 0).all()
    ok = d[d.status == "On Track"]; assert (ok.slack_days >= 2.0).all()
    assert (delivery_table(ORD, OC, None, risk_days=60).status == "On Track").sum() <= (D.status == "On Track").sum()

def test_completed_and_unscheduled_orders_handled():
    o = ORD.copy(); o.loc[0, "status_manual"] = "Completed"; o.loc[1, "include_in_schedule"] = False
    D = delivery_table(o, OC).set_index("order_id")
    assert D.status.iloc[0] == "Completed" and D.status.iloc[1] == "At Risk" and D.reason.iloc[1] == "Not yet scheduled"

def test_machine_table_never_labelled_oee():
    t = kr.machine_table(PLAN, {}); assert not any("oee" in c.lower() for c in t.columns)
