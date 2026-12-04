"""Delivery status per order from the current schedule. Status is only calculated when a due date and schedule exist.
Completed = marked Completed by the user. Delayed = planned completion after due date, or the order cannot be fully scheduled.
At Risk = on time but with less slack than the threshold, not yet scheduled, or (optionally) material not ready."""
import numpy as np
import pandas as pd


def delivery_table(orders_all, oc, readiness=None, risk_days=2.0, include_material_risk=False):
    oc = oc.set_index("order_id")
    rd = readiness.set_index("order_id").readiness if readiness is not None and len(readiness) else pd.Series(dtype=object)
    rows = []
    for o in orders_all.itertuples():
        comp = oc.completion_time.get(o.order_id, pd.NaT) if o.order_id in oc.index else pd.NaT
        complete = bool(oc.complete.get(o.order_id, False)) if o.order_id in oc.index else False
        slack = (o.due_date - pd.Timestamp(comp)).total_seconds() / 86400 if pd.notna(comp) else np.nan
        delay = max(0.0, -slack * 1440) if pd.notna(slack) else np.nan
        mat = rd.get(o.order_id, "No material need")
        reason = ""
        if o.status_manual == "Completed": status, reason = "Completed", "Marked completed"
        elif not o.include_in_schedule: status, reason = "At Risk", "Not yet scheduled"
        elif not complete: status, reason = "Delayed", "Some operations cannot be scheduled"
        elif delay > 0: status, reason = "Delayed", f"Planned completion is {delay / 1440:.1f} days after the due date"
        elif slack < risk_days: status, reason = "At Risk", f"Only {slack:.1f} days of slack (threshold {risk_days:g})"
        elif include_material_risk and mat in ("Shortage", "Delayed supply"): status, reason = "At Risk", f"Material readiness: {mat}"
        else: status = "On Track"
        rows.append({"order_id": o.order_id, "origin": o.origin, "product_id": o.product_id, "running_meter": o.running_meter,
                     "priority_assigned": o.priority_assigned, "priority_level": o.priority_level, "due_date": o.due_date,
                     "planned_completion": comp, "slack_days": slack, "expected_delay_min": delay, "status": status, "reason": reason,
                     "material_readiness": mat})
    return pd.DataFrame(rows)
