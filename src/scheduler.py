"""Finite-capacity flexible job-shop scheduler (dispatching-rule heuristic). No Streamlit imports.

Time is minutes from plan_start. Each machine has a timeline of busy intervals (downtime and locked
operations included); an operation is placed in the earliest gap at or after its ready time, so
machines never overlap. Precedence: an operation is ready only when its predecessor has finished
and the order is released. Heuristic result: 'best schedule found', not a proven optimum."""
import pandas as pd
from .planning_calendar import PlanningCalendar
from .scheduling_rules import sort_key


def _find_slot(busy, ready, dur):
    t = ready
    for s, e in busy:                      # busy is sorted
        if t + dur <= s:
            return t
        t = max(t, e)
    return t


def _overlaps(busy, s, e):
    return any(s < be and bs < e for bs, be in busy)


def _insert(busy, s, e):
    busy.append((s, e)); busy.sort()


def schedule(ops, orders, plan_start, rule="FCFS", weights=None, objective="makespan",
             balance_weight=0.25, unavailable=None, downtime=None, locked=None, horizon_minutes=None, calendar=None,
             operation_priorities=None, objective_weights=None, operation_ready_times=None):
    """
    ops       : DataFrame from build_operations (all rows; infeasible rows are used for reasons only)
    orders    : DataFrame from build_orders (release_date, due_date, priority_raw, urgency_rank, ...)
    unavailable : set of machine codes that cannot be used
    downtime  : {machine: [(start_op_min, end_op_min), ...]} in OPERATING minutes (see planning_calendar)
    calendar  : PlanningCalendar; default = continuous 24x7. All times below are operating minutes from plan start.
    locked    : list of {order_id, op_seq, machine_code, start_min}
    objective : 'makespan' (earliest completion machine) or 'balance' (completion + balance_weight * machine load)
    """
    calendar = calendar or PlanningCalendar(plan_start)
    plan_start = calendar.plan_start
    unavailable = set(unavailable or []); downtime = downtime or {}; locked = locked or []
    operation_priorities = operation_priorities or {}; objective_weights = objective_weights or {}
    operation_ready_times = operation_ready_times or {}
    mins = calendar.to_op

    feas = ops[ops.feasible & ~ops.machine_code.isin(unavailable)]
    opt = {}                                # (order, seq) -> {machine: duration}
    for r in feas.itertuples():
        opt.setdefault((r.order_id, r.op_seq), {})[r.machine_code] = r.duration_minutes
    proc_of = ops.drop_duplicates(["order_id", "op_seq"]).set_index(["order_id", "op_seq"]).process_code.to_dict()
    seqs = ops.groupby("order_id").op_seq.max().to_dict()

    machines = sorted(set(ops.machine_code), key=lambda m: int(m[1:]))
    busy = {m: sorted(downtime.get(m, [])) for m in machines}
    load = {m: 0.0 for m in machines}

    # pre-place locked operations
    lock_map, rejected = {}, []
    for lk in locked:
        key = (lk["order_id"], lk["op_seq"]); m = lk["machine_code"]; s = float(lk["start_min"])
        dur = opt.get(key, {}).get(m)
        if dur is None:
            rejected.append({**lk, "reason": f"{m} is not a feasible/available machine for this operation"}); continue
        if _overlaps(busy[m], s, s + dur):
            rejected.append({**lk, "reason": f"overlaps another operation or downtime on {m}"}); continue
        _insert(busy[m], s, s + dur); lock_map[key] = (m, s, s + dur)

    o = orders.set_index("order_id")
    state = {oid: {"next": 1, "ready": mins(o.loc[oid, "release_date"]), "blocked": None} for oid in o.index}
    due = {oid: mins(o.loc[oid, "due_date"]) for oid in o.index}
    rel = {oid: mins(o.loc[oid, "release_date"]) for oid in o.index}
    rows, unsched = [], []

    def min_dur(key):
        return min(opt[key].values())

    def place(key, ready):
        options = []
        for m, d in opt[key].items():
            s = _find_slot(busy[m], ready, d); e = s + d
            options.append((m, s, e, d, load[m] + d))
        w_makespan = float(objective_weights.get("makespan", 0.0))
        w_balance = float(objective_weights.get("balance", 0.0))
        if w_makespan + w_balance > 0:
            min_end = min(x[2] for x in options); max_end = max(x[2] for x in options)
            min_load = min(x[4] for x in options); max_load = max(x[4] for x in options)
            def normalise(value, low, high):
                return (value - low) / (high - low) if high > low else 0.0
            best = min(options, key=lambda x: (
                w_makespan * normalise(x[2], min_end, max_end)
                + w_balance * normalise(x[4], min_load, max_load),
                x[2], x[1], int(x[0][1:])
            ))
        else:
            best = min(options, key=lambda x: (
                (x[2], x[1], int(x[0][1:])) if objective == "makespan"
                else (x[2] + balance_weight * load[x[0]], x[2], int(x[0][1:]))
            ))
        return best[:4]

    def remaining(oid, seq):
        return sum(min_dur((oid, q)) for q in range(seq, seqs[oid] + 1) if (oid, q) in opt)

    while True:
        pool = []
        for oid, st in state.items():
            seq = st["next"]
            if seq > seqs[oid] or st["blocked"]:
                continue
            key = (oid, seq)
            ready = max(st["ready"], float(operation_ready_times.get(key, st["ready"])))
            if key in lock_map:
                m, s, e = lock_map[key]
                c = {"order_id": oid, "op_seq": seq, "ready": ready, "best": (m, s, e, e - s), "best_start": s}
            elif key not in opt:
                # no feasible, available machine -> unscheduled, blocks the rest of the order
                reasons = ops[(ops.order_id == oid) & (ops.op_seq == seq)]
                why = "; ".join(sorted(set(reasons.infeasible_reason[reasons.infeasible_reason != ""]))) \
                    or "all eligible machines unavailable"
                unsched.append({"order_id": oid, "op_seq": seq, "process_code": proc_of[key], "reason": f"No feasible machine: {why}"})
                for q in range(seq + 1, seqs[oid] + 1):
                    unsched.append({"order_id": oid, "op_seq": q, "process_code": proc_of[(oid, q)], "reason": "Predecessor operation unscheduled"})
                st["blocked"] = True
                continue
            else:
                m, s, e, d = place(key, ready)
                c = {"order_id": oid, "op_seq": seq, "ready": ready, "best": (m, s, e, d), "best_start": s}
            c.update({"release": rel[oid], "due": due[oid], "urgency_rank": o.loc[oid, "urgency_rank"],
                      "min_dur": min_dur(key) if key in opt else c["best"][3],
                      "operation_priority": operation_priorities.get(key, float("inf"))})
            c["remaining_min"] = remaining(oid, seq)
            pool.append(c)
        if not pool:
            break
        t = min(c["best_start"] for c in pool)
        cand = [c for c in pool if c["ready"] <= t] or pool
        chosen = min(cand, key=lambda c: sort_key(rule, c, cand, weights))
        oid, seq = chosen["order_id"], chosen["op_seq"]
        m, s, e, d = chosen["best"]
        st = state[oid]
        if (oid, seq) in lock_map:
            if s < chosen["ready"]:     # precedence or material readiness violated by lock
                unsched.append({"order_id": oid, "op_seq": seq, "process_code": proc_of[(oid, seq)],
                                "reason": "Locked start precedes predecessor completion"})
                for q in range(seq + 1, seqs[oid] + 1):
                    unsched.append({"order_id": oid, "op_seq": q, "process_code": proc_of[(oid, q)], "reason": "Predecessor operation unscheduled"})
                st["blocked"] = True
                continue
            source = "MANUAL_LOCKED"
        else:
            _insert(busy[m], s, e); source = f"RULE_{rule}"
        load[m] += e - s
        rows.append({
            "order_id": oid, "operation_id": f"{oid}-{seq}", "op_seq": seq, "process_code": proc_of[(oid, seq)],
            "machine_code": m, "start_min": s, "end_min": e, "duration_min": e - s,
            "start_time": calendar.to_cal(s, "start"), "end_time": calendar.to_cal(e, "end"),
            "priority_raw": o.loc[oid, "priority_raw"], "priority_assigned": o.loc[oid, "priority_assigned"], "priority_level": o.loc[oid, "priority_level"],
            "assignment_source": source,
            "status": "SCHEDULED_BEYOND_HORIZON" if (horizon_minutes is not None and e > horizon_minutes) else "SCHEDULED",
        })
        st["ready"] = e; st["next"] = seq + 1

    sched = pd.DataFrame(rows)
    return {"schedule": sched, "unscheduled": pd.DataFrame(unsched), "rejected_locks": rejected,
            "meta": {"rule": rule, "objective": objective, "plan_start": plan_start, "horizon_minutes": horizon_minutes}}
