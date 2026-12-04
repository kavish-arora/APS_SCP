"""BOM-based material requirements. Quantity = area x rate [x print colours].
area (m2) = running metres x film width (mm / 1000)  -- the width unit is an unverified assumption (see settings).
BOM rates are SIMULATED demonstration parameters; quantities derived from them keep that lineage."""
import numpy as np
import pandas as pd

WIDTH_MM_TO_M = 1 / 1000.0


def requirement_lines(orders_all, products, routings, widths, bom, schedule, reservations):
    """One row per (order, process step, material). Completed orders are excluded.
    need_ts = start of the order's operation for that process when scheduled, else the order release date.
    Issued quantities (material already consumed) are removed first-in-time; outstanding reservations then cover what is left."""
    w = widths.set_index("No")["Lebar Bahan"]
    prod = products.set_index("product_id")
    rt = routings.set_index("No")["Routing"].astype(str).str.split("-").to_dict()
    start = {}
    if schedule is not None and len(schedule):
        start = {(r.order_id, r.process_code): r.start_time for r in schedule.itertuples()}
    rows = []
    for o in orders_all.itertuples():
        if o.status_manual == "Completed": continue
        p = prod.loc[o.product_id]
        area = o.running_meter * float(w[p.width_no]) * WIDTH_MM_TO_M
        steps = rt[int(p.routing_no)]
        for b in bom.itertuples():
            if b.process_code not in steps: continue
            qty = area * b.rate_kg * (p.colors if b.basis == "PER_M2_PER_COLOUR" else 1.0)
            ts = start.get((o.order_id, b.process_code))
            rows.append({"order_id": o.order_id, "process_code": b.process_code, "material_id": b.material_id, "bom_id": b.bom_id,
                         "area_m2": area, "qty_gross": qty, "need_ts": pd.Timestamp(ts) if ts is not None else pd.Timestamp(o.release_date),
                         "need_basis": "scheduled operation start" if ts is not None else "order release date (not scheduled)"})
    L = pd.DataFrame(rows, columns=["order_id", "process_code", "material_id", "bom_id", "area_m2", "qty_gross", "need_ts", "need_basis"])
    L["qty_issued"] = 0.0; L["qty_remaining"] = L.qty_gross; L["qty_reserved"] = 0.0
    if L.empty: L["qty_open"] = []; return L
    res = reservations.set_index(["order_id", "material_id"]) if len(reservations) else None
    for (oid, mat), g in L.sort_values("need_ts").groupby(["order_id", "material_id"]):
        issued = float(res.issued_qty.get((oid, mat), 0.0)) if res is not None else 0.0
        outstanding = max(float(res.reserved_qty.get((oid, mat), 0.0)) - issued, 0.0) if res is not None else 0.0
        for i in g.index:
            take = min(issued, L.at[i, "qty_gross"]); issued -= take
            L.at[i, "qty_issued"] = take; L.at[i, "qty_remaining"] = L.at[i, "qty_gross"] - take
            cover = min(outstanding, L.at[i, "qty_remaining"]); outstanding -= cover
            L.at[i, "qty_reserved"] = cover
    L["qty_open"] = L.qty_remaining - L.qty_reserved
    return L
