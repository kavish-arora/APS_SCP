"""Independent checker: verifies a schedule against every hard constraint."""
import pandas as pd
from .planning_calendar import PlanningCalendar


def validate_schedule(schedule, ops, orders, plan_start,  # plan_start: Timestamp or PlanningCalendar
                       unavailable=None, downtime=None):
    """Returns a list of violation strings (empty list = valid)."""
    cal = plan_start if isinstance(plan_start, PlanningCalendar) else PlanningCalendar(plan_start)
    v, unavailable, downtime = [], set(unavailable or []), downtime or {}
    if schedule.empty:
        return v
    feas = set(map(tuple, ops[ops.feasible][["order_id", "op_seq", "machine_code"]].values))
    if (schedule.duration_min <= 0).any():
        v.append("Non-positive duration")
    for r in schedule.itertuples():
        if (r.order_id, r.op_seq, r.machine_code) not in feas:
            v.append(f"Order {r.order_id} op {r.op_seq}: {r.machine_code} is not a feasible machine")
        if r.machine_code in unavailable:
            v.append(f"Order {r.order_id} op {r.op_seq}: uses unavailable machine {r.machine_code}")
    for m, g in schedule.sort_values("start_min").groupby("machine_code"):
        g = g.reset_index(drop=True)
        for i in range(1, len(g)):
            if g.start_min[i] < g.end_min[i - 1] - 1e-9:
                v.append(f"Overlap on {m}: orders {g.order_id[i-1]} and {g.order_id[i]}")
        for ds, de in downtime.get(m, []):
            for r in g.itertuples():
                if r.start_min < de and ds < r.end_min:
                    v.append(f"Order {r.order_id} op {r.op_seq} runs during downtime on {m}")
    rel = orders.set_index("order_id").release_date
    for oid, g in schedule.groupby("order_id"):
        g = g.sort_values("op_seq")
        if (g.start_min.iloc[0] < cal.to_op(rel[oid]) - 1e-9):
            v.append(f"Order {oid} starts before its release date")
        for i in range(1, len(g)):
            if g.start_min.iloc[i] < g.end_min.iloc[i - 1] - 1e-9:
                v.append(f"Order {oid}: op {g.op_seq.iloc[i]} starts before op {g.op_seq.iloc[i-1]} finishes")
    return v


# ---------------------------------------------------------------- manual editing
EPS = 1e-6


def _fmt(cal, op_min, side):
    return cal.to_cal(op_min, side).strftime("%d %b %H:%M")


def validate_edit(schedule, ops, orders, calendar, order_id, op_seq, machine, start_ts,
                  downtime_op=None, unavailable=None):
    """Checks one manual change (machine and/or start time). Returns (reasons, proposal).
    reasons == [] means the edit is acceptable; proposal holds start/end/duration in operating minutes.
    Nothing is auto-shifted: a conflicting edit is rejected with the exact reason."""
    downtime_op, unavailable, reasons = downtime_op or {}, set(unavailable or []), []
    cur = schedule[(schedule.order_id == order_id) & (schedule.op_seq == op_seq)]
    if cur.empty:
        return [f"Operation {order_id}-{op_seq} is not in the current schedule."], None
    proc = cur.process_code.iloc[0]
    cand = ops[(ops.order_id == order_id) & (ops.op_seq == op_seq) & (ops.machine_code == machine)]
    if cand.empty:
        return [f"{machine} is not a valid machine for process {proc}: no machine-process assignment exists for it."], None
    if not bool(cand.feasible.iloc[0]):
        reasons.append(f"{machine} is not feasible for order {order_id}: {cand.infeasible_reason.iloc[0]}.")
    if machine in unavailable:
        reasons.append(f"{machine} is marked unavailable.")
    dur = float(cand.duration_minutes.iloc[0])
    if not dur > 0:
        reasons.append("Processing duration must be positive.")
    ts = pd.Timestamp(start_ts)
    start = calendar.to_op(ts)
    if start < -EPS:
        reasons.append(f"Start {ts:%d %b %H:%M} is before the planning start.")
    back = calendar.to_cal(max(start, 0.0), "start")
    if abs((back - ts).total_seconds()) > 60:
        reasons.append(f"Start {ts:%d %b %H:%M} is outside operating hours; the next opening is {back:%d %b %H:%M}.")
    end = start + dur
    rel = calendar.to_op(orders.set_index("order_id").release_date[order_id])
    if start < rel - EPS:
        reasons.append(f"Start is before the order release date ({_fmt(calendar, rel, 'start')}).")
    pred = schedule[(schedule.order_id == order_id) & (schedule.op_seq == op_seq - 1)]
    if not pred.empty and start < pred.end_min.iloc[0] - EPS:
        reasons.append(f"Precedence: operation {op_seq - 1} of order {order_id} finishes {_fmt(calendar, pred.end_min.iloc[0], 'end')}, after this start.")
    succ = schedule[(schedule.order_id == order_id) & (schedule.op_seq == op_seq + 1)]
    if not succ.empty and end > succ.start_min.iloc[0] + EPS:
        reasons.append(f"Precedence: this operation would end {_fmt(calendar, end, 'end')}, after operation {op_seq + 1} starts {_fmt(calendar, succ.start_min.iloc[0], 'start')}.")
    others = schedule[(schedule.machine_code == machine) & ~((schedule.order_id == order_id) & (schedule.op_seq == op_seq))]
    for r in others[(others.start_min < end - EPS) & (others.end_min > start + EPS)].itertuples():
        reasons.append(f"Overlap on {machine} with order {r.order_id} operation {r.op_seq} ({_fmt(calendar, r.start_min, 'start')} to {_fmt(calendar, r.end_min, 'end')}).")
    for ds, de in downtime_op.get(machine, []):
        if start < de - EPS and ds < end - EPS:
            reasons.append(f"{machine} is down from {_fmt(calendar, ds, 'start')} to {_fmt(calendar, de, 'end')}.")
    return reasons, {"order_id": order_id, "op_seq": op_seq, "machine_code": machine, "start_min": start, "end_min": end, "duration_min": dur}


def apply_edit(schedule, calendar, proposal, locked=False, horizon_minutes=None):
    """Returns a new schedule with the proposal applied (the input is not modified)."""
    s = schedule.copy()
    i = s.index[(s.order_id == proposal["order_id"]) & (s.op_seq == proposal["op_seq"])][0]
    s.loc[i, ["machine_code", "start_min", "end_min", "duration_min"]] = [proposal["machine_code"], proposal["start_min"], proposal["end_min"], proposal["duration_min"]]
    s.loc[i, "start_time"] = calendar.to_cal(proposal["start_min"], "start")
    s.loc[i, "end_time"] = calendar.to_cal(proposal["end_min"], "end")
    s.loc[i, "assignment_source"] = "MANUAL_LOCKED" if locked else "MANUAL"
    if horizon_minutes is not None:
        s.loc[i, "status"] = "SCHEDULED_BEYOND_HORIZON" if proposal["end_min"] > horizon_minutes else "SCHEDULED"
    return s
