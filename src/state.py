"""Streamlit session-state glue. Business logic stays in the other modules."""
import hashlib, json
import pandas as pd
import streamlit as st
from . import database as db
from .config import RAW_DIR, UPLOAD_DIR
from .data_loader import load_raw, check_width_workbook_copies
from .settings import PlanningSettings
from .planning import run_plan, run_weighted_plan
from .scheduling.cpsat_optimizer import OBJECTIVE_PRESETS
from .simulated_data import seed_demo
from .material_planning import compute as compute_materials
from .schedule_validation import validate_schedule


@st.cache_data(show_spinner=False)
def _load_raw_cached(path):
    import pathlib
    d = pathlib.Path(path)
    try: cc = check_width_workbook_copies(d)
    except Exception: cc = {}
    return load_raw(d), cc


def init_state():
    ss = st.session_state
    if "initialised" in ss:
        old_weights = ss.get("objective_weights", {})
        if "setup" not in old_weights:
            ss.objective_weights = {
                "tardiness": float(old_weights.get("tardiness", 0.30)),
                "priority": float(old_weights.get("priority", 0.15)),
                "setup": 0.20,
                "makespan": float(old_weights.get("makespan", 0.15)),
                "imbalance": float(old_weights.get("balance", 0.10)),
                "stability": 0.10,
            }
        ss.setdefault("weighted_time_limit_s", 30)
        ss.setdefault("weighted_gap", 0.01)
        return
    db.init_db()
    use_upload = db.get_setting("active_dataset") == "uploaded" and UPLOAD_DIR.exists()
    ss.dataset_source = "uploaded replacement" if use_upload else "original source"
    ss.raw, ss.copy_check = _load_raw_cached(str(UPLOAD_DIR if use_upload else RAW_DIR))
    seed_demo(ss.raw)                      # registers the real-record count and seeds the capped demonstration data once
    ss.settings = PlanningSettings.from_dict(db.load_settings())
    ss.rule, ss.objective = "FCFS", "makespan"
    ss.objective_weights = OBJECTIVE_PRESETS["Balanced"].copy()
    ss.weighted_iterations = 150
    ss.weighted_time_limit_s = 30
    ss.weighted_gap = 0.01
    ss.plan = None
    ss.draft, ss.draft_edits, ss.saved_unlocked = None, [], 0
    ss.initialised = True


def current_inputs(weights=None):
    """Everything besides settings/rule that shapes the plan. All of it lives in SQLite."""
    return {"downtime_events": db.downtime_events(), "unavailable": db.unavailable_machines(), "locked": db.locks(),
            "priority_overrides": db.priority_overrides(), "capacity": db.capacities(), "order_edits": db.order_edits(),
            "user_orders": db.user_orders(), "weights": weights}


def inputs_key(settings, rule, objective, weights):
    parts = {"s": settings.fingerprint(), "rule": rule, "obj": objective, "w": weights,
             "down": db.downtime_events().astype(str).values.tolist(), "un": sorted(db.unavailable_machines()),
             "locks": db.locks(), "prio": db.priority_overrides(), "cap": db.capacities(), "oe": db.order_edits(), "uo": db.user_orders().astype(str).values.tolist()}
    if rule == "WEIGHTED":
        parts["objective_weights"] = st.session_state.objective_weights
        parts["time_limit_s"] = st.session_state.get("weighted_time_limit_s", 30)
        parts["gap"] = st.session_state.get("weighted_gap", 0.01)
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:12]


def ensure_plan(weights=None, force=False, progress_callback=None):
    """Recomputes the plan when any input changed (settings, rule, downtime, machine status, locks)."""
    ss = st.session_state
    key = inputs_key(ss.settings, ss.rule, ss.objective, weights)
    if force or ss.plan is None or ss.plan_key != key:
        inp = current_inputs(weights)
        if ss.rule == "WEIGHTED":
            candidate = run_weighted_plan(
                ss.raw, ss.settings, inp, ss.objective_weights,
                time_limit_s=ss.get("weighted_time_limit_s", 30),
                gap=ss.get("weighted_gap", 0.01), warm_start=ss.plan,
                progress_callback=progress_callback,
            )
        else:
            candidate = run_plan(ss.raw, ss.settings, rule=ss.rule, objective=ss.objective, **inp)
            candidate["inputs"] = inp
        if candidate.get("status") == "INFEASIBLE":
            raise ValueError("The current schedule is infeasible; the saved plan was not replaced.")
        violations = validate_schedule(
            candidate["schedule"], candidate["ops"], candidate["orders"],
            candidate["calendar"], candidate.get("unavailable"),
            candidate.get("downtime_op"),
        )
        if violations:
            raise ValueError(
                "Schedule validation failed; the saved plan was not replaced: "
                + "; ".join(violations)
            )
        ss.plan = candidate
        ss.plan_key = key
        ss.dropped_unlocked = ss.get("saved_unlocked", 0)   # unlocked manual edits do not survive a recompute
        ss.draft, ss.draft_edits, ss.saved_unlocked = None, [], 0
        if not ss.plan["schedule"].empty:
            db.save_schedule(ss.plan["schedule"])
    return ss.plan


def generate_plan(rule, objective, weights=None, objective_weights=None, iterations=None,
                  progress_callback=None, time_limit_s=None, gap=0.01):
    """Build and activate a plan only after the requested schedule has completed successfully."""
    ss = st.session_state
    inputs = current_inputs(weights)
    if rule == "WEIGHTED":
        selected_weights = dict(objective_weights or ss.objective_weights)
        selected_time_limit = float(
            time_limit_s if time_limit_s is not None
            else ss.get("weighted_time_limit_s", 30)
        )
        plan = run_weighted_plan(
            ss.raw, ss.settings, inputs, selected_weights,
            time_limit_s=selected_time_limit,
            gap=gap, warm_start=ss.plan, progress_callback=progress_callback,
        )
        if plan["status"] == "INFEASIBLE":
            raise ValueError("CP-SAT proved that no schedule satisfies the modeled constraints.")
    else:
        selected_weights = ss.objective_weights
        plan = run_plan(
            ss.raw, ss.settings, rule=rule, objective=objective, **inputs,
        )
    plan["inputs"] = inputs
    return activate_plan(
        plan, rule, objective, selected_weights, weights=weights,
        time_limit_s=selected_time_limit if rule == "WEIGHTED" else None,
        gap=gap if rule == "WEIGHTED" else None,
    )


def activate_plan(plan, rule="WEIGHTED", objective="weighted", objective_weights=None,
                  weights=None, time_limit_s=None, gap=None):
    """Validate a candidate before replacing or persisting the live schedule."""
    violations = validate_schedule(
        plan["schedule"], plan["ops"], plan["orders"], plan["calendar"],
        plan.get("unavailable"), plan.get("downtime_op"),
    )
    if violations:
        raise ValueError(
            "Schedule validation failed; the live plan was not changed: "
            + "; ".join(violations)
        )
    if plan.get("status") == "INFEASIBLE":
        raise ValueError("The infeasible candidate cannot be activated.")

    ss = st.session_state
    ss.rule, ss.objective = rule, objective
    if objective_weights is not None:
        ss.objective_weights = dict(objective_weights)
    if time_limit_s is not None:
        ss.weighted_time_limit_s = float(time_limit_s)
    if gap is not None:
        ss.weighted_gap = float(gap)
    ss.plan = plan
    ss.plan_key = inputs_key(ss.settings, rule, objective, weights)
    ss.dropped_unlocked = ss.get("saved_unlocked", 0)
    ss.draft, ss.draft_edits, ss.saved_unlocked = None, [], 0
    if not plan["schedule"].empty:
        db.save_schedule(plan["schedule"])
    return plan


def mark_inputs_current(weights=None):
    """Call after persisting a manual edit so the saved schedule is not recomputed away."""
    ss = st.session_state
    ss.plan_key = inputs_key(ss.settings, ss.rule, ss.objective, weights)


def materials_view(plan):
    """Inventory, MRP, procurement and readiness for the CURRENT plan, from the shared database."""
    return compute_materials(st.session_state.raw, plan, include_safety=st.session_state.get("mrp_safety", True))
