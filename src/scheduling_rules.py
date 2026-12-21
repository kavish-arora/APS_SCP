"""Dispatching rules. A rule turns a candidate operation into a sort key; the LOWEST key is dispatched first.
Tie-breaking (all rules): order_id ascending, then op_seq ascending."""
from .config import PRIORITY_BANDS

RULES = ["FCFS", "SPT", "EDD", "PRIORITY"]
RULE_LABELS = {"FCFS": "FCFS - First Come First Served", "SPT": "SPT - Shortest Processing Time",
               "EDD": "EDD - Earliest Due Date", "PRIORITY": "Priority-Based",
               "WEIGHTED": "Weighted multi-objective (CP-SAT)"}

# Priority-Based score = sum of weight * component, each component in [0, 1]. Higher score is dispatched first.
#   priority     : (6 - urgency_rank) / 5            (rank 1 = most urgent, needs a priority convention)
#   due_urgency  : 1 / (1 + max(slack_days, 0))      slack = due - ready - remaining shortest processing time
#   processing   : 1 - normalised shortest processing time among current candidates (short first)
#   availability : 1 - normalised wait for a machine among current candidates (less waiting first)
DEFAULT_WEIGHTS = {"priority": 0.40, "due_urgency": 0.35, "processing": 0.15, "availability": 0.10}


def _norm(v, lo, hi):
    return 0.0 if hi <= lo else (v - lo) / (hi - lo)


def sort_key(rule, c, pool, weights=None):
    tie = (c["order_id"], c["op_seq"])
    if rule == "FCFS":
        return (c["release"], c["ready"]) + tie
    if rule == "SPT":
        return (c["min_dur"], c["release"]) + tie
    if rule == "EDD":
        return (c["due"], c["release"]) + tie
    if rule == "PRIORITY":
        w = {**DEFAULT_WEIGHTS, **(weights or {})}
        rank = c["urgency_rank"]
        if rank is None or rank != rank:
            raise ValueError("Priority-Based scheduling needs a priority convention (priority_level is not set).")
        d_lo = min(x["min_dur"] for x in pool); d_hi = max(x["min_dur"] for x in pool)
        w_lo = min(x["best_start"] - x["ready"] for x in pool); w_hi = max(x["best_start"] - x["ready"] for x in pool)
        slack_days = max(c["due"] - c["ready"] - c["remaining_min"], 0) / 1440.0
        score = (w["priority"] * (6 - rank) / 5.0
                 + w["due_urgency"] * 1.0 / (1.0 + slack_days)
                 + w["processing"] * (1 - _norm(c["min_dur"], d_lo, d_hi))
                 + w["availability"] * (1 - _norm(c["best_start"] - c["ready"], w_lo, w_hi)))
        return (-score, c["due"], c["min_dur"]) + tie
    if rule == "WEIGHTED":
        return (c["operation_priority"], c["due"], c["min_dur"]) + tie
    raise ValueError(f"Unknown rule {rule}")
