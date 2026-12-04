"""What-if scenarios (breakdown, urgent order, capacity change, priority change). Scenarios never overwrite live data."""
from .resource_impact import apply_change, impact_preview  # noqa: F401
from . import database as db


def save(name, kind, params, rule, objective, summary, path=None):
    db.save_scenario(name, kind, params, rule, objective, summary, path)


def saved(path=None):
    return db.scenarios(path)
