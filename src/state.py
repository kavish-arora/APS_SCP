"""Streamlit session-state glue. Business logic stays in the other modules."""
import hashlib, json
import pandas as pd
import streamlit as st
from . import database as db
from .config import RAW_DIR, UPLOAD_DIR
from .data_loader import load_raw, check_width_workbook_copies
from .settings import PlanningSettings
from .planning import run_plan
from .simulated_data import seed_demo
from .material_planning import compute as compute_materials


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
        return
    db.init_db()
    use_upload = db.get_setting("active_dataset") == "uploaded" and UPLOAD_DIR.exists()
    ss.dataset_source = "uploaded replacement" if use_upload else "original source"
    ss.raw, ss.copy_check = _load_raw_cached(str(UPLOAD_DIR if use_upload else RAW_DIR))
    seed_demo(ss.raw)                      # registers the real-record count and seeds the capped demonstration data once
    ss.settings = PlanningSettings.from_dict(db.load_settings())
    ss.rule, ss.objective = "FCFS", "makespan"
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
    return hashlib.sha1(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:12]


def ensure_plan(weights=None, force=False):
    """Recomputes the plan when any input changed (settings, rule, downtime, machine status, locks)."""
    ss = st.session_state
    key = inputs_key(ss.settings, ss.rule, ss.objective, weights)
    if force or ss.plan is None or ss.plan_key != key:
        inp = current_inputs(weights)
        ss.plan = run_plan(ss.raw, ss.settings, rule=ss.rule, objective=ss.objective, **inp)
        ss.plan["inputs"] = inp
        ss.plan_key = key
        ss.dropped_unlocked = ss.get("saved_unlocked", 0)   # unlocked manual edits do not survive a recompute
        ss.draft, ss.draft_edits, ss.saved_unlocked = None, [], 0
        if not ss.plan["schedule"].empty:
            db.save_schedule(ss.plan["schedule"])
    return ss.plan


def mark_inputs_current(weights=None):
    """Call after persisting a manual edit so the saved schedule is not recomputed away."""
    ss = st.session_state
    ss.plan_key = inputs_key(ss.settings, ss.rule, ss.objective, weights)


def materials_view(plan):
    """Inventory, MRP, procurement and readiness for the CURRENT plan, from the shared database."""
    return compute_materials(st.session_state.raw, plan, include_safety=st.session_state.get("mrp_safety", True))
