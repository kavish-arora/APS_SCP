"""One entry point that turns settings into a complete plan. Call it again whenever any setting,
order, machine status or downtime changes: durations, calendar, capacity, utilisation, makespan,
bottleneck status and tardiness are all recomputed from the inputs (nothing is cached across calls)."""
import pandas as pd
from .preprocessing import build_all
from .scheduler import schedule
from .planning_calendar import PlanningCalendar, downtime_to_op_intervals
from .kpi_calculations import schedule_metrics
from .scheduling.cpsat_optimizer import optimise


def run_plan(raw, settings, rule="FCFS", downtime_events=None, unavailable=None, locked=None,
             weights=None, objective="makespan", priority_overrides=None, capacity=None, order_edits=None, user_orders=None,
             operation_priorities=None, objective_weights=None):
    settings.validate()
    H = settings.operating_hours_per_day
    cap_f = {m: (min(float(v["hours"]), H) / H, float(v["pct"]) / 100.0) for m, v in (capacity or {}).items()}
    t = build_all(raw, settings.priority_convention, settings.include_setup,
                  settings.enforce_colour_limit, settings.speed_factor, priority_overrides, cap_f, order_edits, user_orders)
    orders = t["orders"]
    # plan start comes from the SOURCE data so user orders never shift the time axis that locks and edits rely on
    plan_start = pd.Timestamp(settings.plan_start) if settings.plan_start else raw["order"]["InDate"].min()
    cal = PlanningCalendar(plan_start, settings.operating_hours_per_day, settings.operating_days_per_week,
                           settings.day_start_hour)
    down_op = downtime_to_op_intervals(downtime_events, cal)
    h_op = cal.horizon_op_minutes(settings.horizon_days)
    locked = [{**lk, "start_min": cal.to_op(lk["start_ts"])} if "start_ts" in lk else lk for lk in (locked or [])]
    res = schedule(t["operations"], orders, plan_start, rule=rule, weights=weights, objective=objective,
                   unavailable=unavailable, downtime=down_op, locked=locked, horizon_minutes=h_op, calendar=cal,
                   operation_priorities=operation_priorities, objective_weights=objective_weights)
    codes = list(raw["machine"].Code)
    res["metrics"] = schedule_metrics(res, t["operations"], orders, codes, cal, settings.horizon_days, down_op, unavailable)
    res.update({"machine_codes": codes, "horizon_op": h_op, "ops": t["operations"], "orders": orders, "tables": t, "calendar": cal, "settings": settings,
                "downtime_op": down_op, "capacity": capacity or {}, "unavailable": set(unavailable or []), "fingerprint": settings.fingerprint(),
                "calendar_label": settings.calendar_label()})
    return res


def run_weighted_plan(raw, settings, inputs, objective_weights, time_limit_s=30,
                      gap=0.01, warm_start=None, progress_callback=None):
    """Prepare existing planning inputs, then solve them with the CP-SAT engine."""
    problem = run_plan(raw, settings, rule="FCFS", **inputs)
    problem["inputs"] = inputs
    return optimise(
        problem, objective_weights, time_limit_s=time_limit_s, gap=gap,
        warm_start=warm_start, progress_callback=progress_callback,
    )


def recompute_metrics(plan, schedule):
    """KPIs, capacity and tardiness for an edited schedule (same inputs, different assignments)."""
    res = {"schedule": schedule, "unscheduled": plan["unscheduled"]}
    return schedule_metrics(res, plan["ops"], plan["orders"], plan["machine_codes"], plan["calendar"],
                            plan["settings"].horizon_days, plan["downtime_op"], plan["unavailable"])
