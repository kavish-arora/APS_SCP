"""Order helpers: routing lookup, validation of new orders, and scheduling status."""
import numpy as np
import pandas as pd


def routing_steps(product_id, products, routings):
    r = products.loc[products.product_id == product_id, "routing_no"]
    if r.empty: raise KeyError(f"Unknown product {product_id}")
    return str(routings.set_index("No").loc[int(r.iloc[0]), "Routing"]).split("-")


def validate_order_fields(product_id, qty, priority, release, due, products, routings, mp_map, plan_start, scale=(1, 5)):
    """Rules for creating or editing an order. Returns a list of error strings (empty = valid)."""
    errs = []
    if product_id not in set(products.product_id): return [f"Product {product_id} does not exist in the product table."]
    if not (qty and qty > 0): errs.append("Quantity (running metres) must be positive.")
    if int(priority) != priority or not (scale[0] <= priority <= scale[1]): errs.append(f"Priority must be a whole number from {scale[0]} to {scale[1]} (the dataset's Prioritas scale).")
    release, due = pd.Timestamp(release), pd.Timestamp(due)
    if due <= release: errs.append("Due date must be after the release date.")
    if release < pd.Timestamp(plan_start): errs.append(f"Release date is before the planning start ({pd.Timestamp(plan_start):%d %b %Y}).")
    steps = routing_steps(product_id, products, routings)
    missing = [p for p in steps if p not in set(mp_map.process_code)]
    if missing: errs.append(f"The product's route needs process(es) {missing} that no machine can perform.")
    return errs


def status_table(orders_all, oc, unscheduled):
    """Scheduling status per order. oc = order_completion table of the ACTIVE orders."""
    oc = oc.set_index("order_id")
    uns_orders = set(unscheduled.order_id) if len(unscheduled) else set()
    rows = []
    for o in orders_all.itertuples():
        if o.status_manual == "Completed": st = "Completed"
        elif not o.include_in_schedule: st = "Pending (not scheduled)"
        elif o.order_id in uns_orders or not bool(oc.complete.get(o.order_id, False)): st = "Unscheduled operations"
        elif bool(oc.tardy.get(o.order_id, False)): st = "Delayed"
        else: st = "Scheduled on time"
        rows.append({"order_id": o.order_id, "status": st,
                     "planned_completion": oc.completion_time.get(o.order_id, pd.NaT) if o.include_in_schedule else pd.NaT,
                     "expected_delay_min": oc.tardiness_calendar_min.get(o.order_id, np.nan) if o.include_in_schedule else np.nan})
    return pd.DataFrame(rows)


def eligible_machines(product_colors, process_code, machines, mp_map, enforce_colour):
    """Machines that can run a routing step for a product, with the colour rule applied to printers that have a valid Color."""
    out = []
    for mc in mp_map.loc[mp_map.process_code == process_code, "machine_code"]:
        col = machines.set_index("Code").loc[mc, "Color"]
        ok = True
        if process_code == "P1" and enforce_colour and pd.notna(col) and col > 0 and col < product_colors: ok = False
        out.append((mc, ok))
    return out
