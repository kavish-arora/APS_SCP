"""Builds application tables from the raw workbooks. Raw values are never modified."""
import pandas as pd
from .config import (MACHINE_NAME_ALIASES, PRIORITY_BANDS, PRIORITY_CONVENTIONS, PRIORITY_LEVELS)

MIN_PER_DAY = 1440


def build_machine_process_map(machines, processes):
    """Machine-to-process eligibility from name evidence only (no key exists in the workbooks).
    Returns one row per (machine, process) pair with the evidence used."""
    rows = []
    for _, m in machines.iterrows():
        mname = str(m["Machine Name"]).lower()
        kw = next((k for k in MACHINE_NAME_ALIASES if k in mname), None)
        if kw is None:
            continue
        target = MACHINE_NAME_ALIASES[kw]
        for _, p in processes.iterrows():
            if target in str(p["Process"]).lower():
                rows.append({
                    "machine_code": m["Code"], "process_code": p["Code"],
                    "evidence": f"machine name contains '{kw}' ~ process name contains '{target}'",
                    "basis": "NAME_MATCH (no explicit key in workbooks)",
                })
    return pd.DataFrame(rows)


def parse_routings(routing):
    out = routing.copy()
    out["steps"] = out["Routing"].astype(str).str.split("-")
    return out


def orient_priority(value, convention):
    """Application priority (1..5, 5 = Critical) -> (urgency_rank, level). Rank 1 is the most urgent."""
    if convention is None:
        return None, None
    if convention not in PRIORITY_CONVENTIONS:
        raise ValueError(f"Unknown priority convention: {convention}")
    v = int(value)
    if v not in PRIORITY_LEVELS:
        raise ValueError(f"Priority {v} is outside the application scale 1..5")
    return 6 - v, PRIORITY_LEVELS[v]


def build_products(product, width):
    w = width.rename(columns={"No": "width_no", "Lebar Bahan": "width_mm_label"})[["width_no", "Tipe Press Roll", "width_mm_label"]]
    p = product.rename(columns={"No": "product_id", "Lebar Bahan": "width_no", "Jumlah Warna": "colors", "Routing": "routing_no"})
    return p.merge(w, on="width_no", how="left")


def build_orders(order, priority_convention=None, priority_overrides=None, edits=None, user_orders=None):
    """Returns (orders_all, orders_active).
    Original workbook values are preserved in *_original columns; user edits and user-created orders are labelled by origin.
    priority_raw is the original Prioritas value (empty for user-created orders); priority_assigned is the application field."""
    o = order.rename(columns={
        "No": "order_id", "Prioritas": "priority_raw", "Tipe Produk": "product_id",
        "Running Meter": "running_meter", "InDate": "release_date", "Deadline": "due_date",
        "Day": "lead_days", "Due Dates": "due_minutes_from_release"}).copy()
    for c in ("running_meter", "release_date", "due_date"): o[c + "_original"] = o[c]
    o["status_manual"] = None
    for oid, e in (edits or {}).items():
        i = o.index[o.order_id == oid]
        if len(i) == 0: continue
        for col, key in (("running_meter", "running_meter"), ("release_date", "release_date"), ("due_date", "due_date"), ("status_manual", "status")):
            if e.get(key) is not None and not (isinstance(e[key], float) and e[key] != e[key]):
                o.loc[i, col] = pd.Timestamp(e[key]) if key.endswith("_date") else e[key]
    o["origin"] = "ORIGINAL"; o["include_in_schedule"] = True
    o["priority_assigned"] = o["priority_raw"]
    if user_orders is not None and len(user_orders):
        u = user_orders.rename(columns={"status": "status_manual"}).copy()
        u["priority_raw"] = float("nan"); u["origin"] = "USER_CREATED"
        u["lead_days"] = (u.due_date - u.release_date).dt.days
        o = pd.concat([o, u[[c for c in u.columns if c in o.columns]]], ignore_index=True)
    o["status_manual"] = o["status_manual"].replace({"Pending": None})
    ov = priority_overrides or {}
    o["priority_assigned"] = [int(ov.get(oid, a)) for oid, a in zip(o["order_id"], o["priority_assigned"])]
    ranks, levels = zip(*[orient_priority(v, priority_convention) for v in o["priority_assigned"]])
    o["urgency_rank"], o["priority_level"] = list(ranks), list(levels)
    active = o[(o.status_manual != "Completed") & o.include_in_schedule].reset_index(drop=True)
    return o, active


def _valid_colour(v):
    """A usable machine Color is a positive number. Missing/invalid is never read as 0 or unlimited."""
    return pd.notna(v) and pd.api.types.is_number(v) and v > 0


def build_operations(orders, products, routings, machines, mp_map, include_setup=True, enforce_colour_limit=True, speed_factor=1.0, capacity=None):
    """One row per (order, routing step, eligible machine).
    duration (minutes) = running_meter / (MinSpeed * Ratio Speed * speed_factor) [+ SetupTime minutes].
    speed_factor = metres per minute per workbook speed unit (unit unverified; set in settings).
    capacity: {machine: (hours_fraction, capacity_pct_fraction)} demonstration adjustments. Reduced working hours and reduced
    capacity both lengthen the machine's operating-time duration: run / pct_fraction, then (run + setup) / hours_fraction.
    Printer colour capacity (modelling assumption, not a verified source fact):
      ON : a printer with a valid Color value is feasible only if Color >= product colours.
           Printers without a valid Color value are not subject to the rule and are flagged.
      OFF: the constraint is ignored (relaxed-constraint sensitivity analysis)."""
    rt = parse_routings(routings).set_index("No")["steps"].to_dict()
    mach = machines.set_index("Code")
    rows = []
    for _, o in orders.iterrows():
        prod = products.loc[products.product_id == o["product_id"]].iloc[0]
        for seq, proc in enumerate(rt[int(prod["routing_no"])], start=1):
            for mc in mp_map.loc[mp_map.process_code == proc, "machine_code"]:
                m = mach.loc[mc]
                feasible, reason, rule = True, "", "N/A"
                if proc == "P1":
                    if not enforce_colour_limit:
                        rule = "NOT_APPLIED_OFF"
                    elif not _valid_colour(m["Color"]):
                        rule = "NOT_APPLIED_NO_VALID_COLOR"
                    else:
                        rule = "APPLIED"
                        if m["Color"] < prod["colors"]:
                            feasible = False
                            reason = f"printer colour capacity {int(m['Color'])} < product colours {int(prod['colors'])}"
                run = o["running_meter"] / (m["MinSpeed"] * m["Ratio Speed"] * speed_factor)
                setup = float(m["SetupTime"]) if include_setup else 0.0
                hf, pf = (capacity or {}).get(mc, (1.0, 1.0))
                rows.append({
                    "order_id": o["order_id"], "op_seq": seq, "process_code": proc, "machine_code": mc,
                    "feasible": feasible, "infeasible_reason": reason, "colour_rule": rule,
                    "run_minutes": run, "setup_minutes": setup, "capacity_factor": hf * pf,
                    "duration_minutes": (run / pf + setup) / hf,
                })
    return pd.DataFrame(rows)


def build_all(raw, priority_convention=None, include_setup=True, enforce_colour_limit=True, speed_factor=1.0, priority_overrides=None, capacity=None,
              order_edits=None, user_orders=None):
    mp = build_machine_process_map(raw["machine"], raw["process"])
    products = build_products(raw["product"], raw["width"])
    orders_all, orders = build_orders(raw["order"], priority_convention, priority_overrides, order_edits, user_orders)
    ops = build_operations(orders, products, raw["routing"], raw["machine"], mp, include_setup, enforce_colour_limit, speed_factor, capacity)
    return {"machine_process_map": mp, "products": products, "orders": orders, "orders_all": orders_all, "operations": ops}
