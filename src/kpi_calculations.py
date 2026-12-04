"""KPIs from a schedule. Everything is computed in minutes; convert for display with src/units.py.
Capacity: nominal available = operating hours/day x 60 x planning days (operating days in the horizon),
minus merged downtime. Utilisation = scheduled busy minutes / net available minutes."""
import numpy as np
import pandas as pd
from .planning_calendar import clipped_minutes


def order_completion(schedule, orders, calendar, n_ops_by_order):
    o = orders.set_index("order_id")
    out = pd.DataFrame(index=o.index)
    out["due_date"] = o.due_date
    out["due_op_min"] = [calendar.to_op(d) for d in o.due_date]
    if schedule.empty:
        done = pd.DataFrame(columns=["completion_op_min", "completion_time", "ops_done"])
    else:
        done = schedule.groupby("order_id").agg(completion_op_min=("end_min", "max"),
                                                completion_time=("end_time", "max"), ops_done=("op_seq", "count"))
    out = out.join(done)
    out["ops_total"] = pd.Series(n_ops_by_order)
    out["complete"] = out.ops_done.fillna(0) == out.ops_total
    out.loc[~out.complete, ["completion_op_min", "completion_time"]] = [np.nan, pd.NaT]
    out["tardiness_op_min"] = (out.completion_op_min - out.due_op_min).clip(lower=0)
    out["tardiness_calendar_min"] = ((pd.to_datetime(out.completion_time) - out.due_date).dt.total_seconds() / 60).clip(lower=0)
    out["tardy"] = out.tardiness_calendar_min > 0
    return out.reset_index()


def capacity_table(schedule, machine_codes, calendar, horizon_days, downtime_op=None, unavailable=None):
    """Per-machine capacity, utilisation and bottleneck status for the planning horizon."""
    downtime_op = downtime_op or {}; unavailable = set(unavailable or [])
    nominal = calendar.nominal_available_minutes(horizon_days)
    h_op = calendar.horizon_op_minutes(horizon_days)
    makespan_end = float(schedule.end_min.max()) if not schedule.empty else 0.0
    rows = []
    for m in machine_codes:
        s = schedule[schedule.machine_code == m] if not schedule.empty else schedule
        iv = list(zip(s.start_min, s.end_min)) if not s.empty else []
        down = nominal if m in unavailable else clipped_minutes(downtime_op.get(m, []), 0, h_op)
        net = max(nominal - down, 0.0)
        busy_total = float(s.duration_min.sum()) if not s.empty else 0.0
        busy_h = clipped_minutes(iv, 0, h_op)
        win_net = max(makespan_end - (makespan_end if m in unavailable else clipped_minutes(downtime_op.get(m, []), 0, makespan_end)), 0.0)
        rows.append({"machine_code": m, "nominal_available_min": nominal, "downtime_min": down, "net_available_min": net,
                     "busy_min_total": busy_total, "busy_min_in_horizon": busy_h,
                     "utilisation_horizon": busy_h / net if net > 0 else np.nan,
                     "utilisation_schedule_window": busy_total / win_net if win_net > 0 else np.nan,
                     "load_ratio": busy_total / net if net > 0 else (np.inf if busy_total > 0 else np.nan),
                     "idle_min_in_horizon": max(net - busy_h, 0.0)})
    t = pd.DataFrame(rows)
    def status(r):
        if r.machine_code in unavailable: return "UNAVAILABLE"
        if r.load_ratio > 1: return "OVERLOADED"
        if r.load_ratio > 0.9: return "AT_RISK"
        return "NORMAL"
    t["status"] = t.apply(status, axis=1)
    finite = t.load_ratio.replace(np.inf, np.nan)
    t["bottleneck"] = (t.load_ratio == finite.max()) & (finite.max() > 0)
    return t


def schedule_metrics(result, ops, orders, machine_codes, calendar, horizon_days, downtime_op=None, unavailable=None):
    s = result["schedule"]; u = result["unscheduled"]
    n_ops = ops.drop_duplicates(["order_id", "op_seq"]).groupby("order_id").size().to_dict()
    oc = order_completion(s, orders, calendar, n_ops)
    cap = capacity_table(s, machine_codes, calendar, horizon_days, downtime_op, unavailable)
    avail = cap[cap.status != "UNAVAILABLE"]
    return {
        "makespan_op_min": float(s.end_min.max() - s.start_min.min()) if not s.empty else float("nan"),
        "makespan_calendar_min": float((s.end_time.max() - s.start_time.min()).total_seconds() / 60) if not s.empty else float("nan"),
        "avg_utilisation": float(avail.utilisation_schedule_window.mean()) if len(avail) else float("nan"),
        "max_utilisation": float(avail.utilisation_schedule_window.max()) if len(avail) else float("nan"),
        "workload_imbalance_std_min": float(cap.busy_min_total.std(ddof=0)),
        "total_tardiness_min": float(oc.tardiness_calendar_min.sum(skipna=True)),
        "total_tardiness_op_min": float(oc.tardiness_op_min.sum(skipna=True)),
        "tardy_orders": int(oc.tardy.sum()), "incomplete_orders": int((~oc.complete).sum()),
        "unscheduled_ops": int(len(u)),
        "ops_beyond_horizon": int((s.status == "SCHEDULED_BEYOND_HORIZON").sum()) if not s.empty else 0,
        "bottleneck_machine": (cap.loc[cap.bottleneck, "machine_code"].tolist() or [None])[0],
        "capacity": cap, "order_completion": oc,
    }
