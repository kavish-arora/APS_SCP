"""Single-level, time-phased MRP. Per material, demand lines (need dates from the schedule) and scheduled receipts
(purchase orders that are Created or In Transit) are netted against usable stock = on hand - reserved - safety stock.
Planned purchase orders are DERIVED records: they carry lineage and are not simulated observations."""
import math
import numpy as np
import pandas as pd

EPS = 1e-9


def _offer(offers, material_id):
    o = offers[offers.material_id == material_id]
    return None if o.empty else o.sort_values(["lead_time_days", "lot_size"]).iloc[0]


def run_mrp(lines, stock, offers, pos, as_of, include_safety=True):
    as_of = pd.Timestamp(as_of)
    summary, line_rows, planned, alerts = [], [], [], []
    for st in stock.itertuples():
        mat = st.material_id
        L = lines[(lines.material_id == mat) & (lines.qty_open > EPS)].sort_values(["need_ts", "order_id"]) if len(lines) else lines
        P = pos[(pos.material_id == mat) & pos.status.isin(["Created", "In Transit"])] if len(pos) else pos
        safety = st.safety_stock if include_safety else 0.0
        usable = st.on_hand - st.reserved - safety
        receipts = [(pd.Timestamp(r.expected_date), 0, i, r.qty - (r.received_qty or 0.0), r.po_id) for i, r in enumerate(P.itertuples())]
        demands = [(l.need_ts, 1, i, l.qty_open, idx) for i, (idx, l) in enumerate(L.iterrows())]
        events = sorted(receipts + demands, key=lambda e: (e[0], e[1], e[2]))
        bal, min_bal, first_short = usable, usable, (as_of if usable < -EPS else None)
        for ts, kind, _, qty, ref in events:
            if kind == 0: bal += qty; continue
            after = bal - qty
            short = max(0.0, min(qty, -after))
            later = any(r[0] > ts for r in receipts)
            line = L.loc[ref]
            state = "Covered" if short <= EPS else ("Delayed supply" if later else "Short")
            line_rows.append({"order_id": line.order_id, "material_id": mat, "process_code": line.process_code, "need_ts": ts, "need_basis": line.need_basis,
                              "qty_gross": line.qty_gross, "qty_open": qty, "short_qty": short, "state": state})
            if short > EPS and first_short is None: first_short = ts
            bal = after; min_bal = min(min_bal, bal)
        peak = max(0.0, -min_bal)
        gross = float(L.qty_remaining.sum()) if len(L) else 0.0
        open_q = float(L.qty_open.sum()) if len(L) else 0.0
        rec_total = sum(r[3] for r in receipts)
        net_total = max(0.0, open_q - usable - rec_total)
        offer = _offer(offers, mat)
        row = {"material_id": mat, "description": st.description, "on_hand": st.on_hand, "reserved": st.reserved, "safety_stock": st.safety_stock,
               "available": st.available, "gross_requirement": gross, "reserved_cover": float(L.qty_reserved.sum()) if len(L) else 0.0,
               "scheduled_receipts": rec_total, "net_requirement": net_total, "peak_deficit": peak, "first_shortage": first_short,
               "planned_qty": 0.0, "supplier": None, "lead_time_days": None, "planned_order_date": pd.NaT, "planned_arrival": pd.NaT, "days_late": 0.0}
        if peak > EPS:
            if offer is None:
                alerts.append(("error", f"{mat}: shortage of {peak:,.0f} but no supplier offer exists."))
            else:
                qty = math.ceil(peak / offer.lot_size - 1e-12) * offer.lot_size
                order_date = max(as_of, first_short - pd.Timedelta(days=float(offer.lead_time_days)))
                arrival = order_date + pd.Timedelta(days=float(offer.lead_time_days))
                late = max(0.0, (arrival - first_short).total_seconds() / 86400)
                row.update({"planned_qty": qty, "supplier": offer.supplier_name, "lead_time_days": offer.lead_time_days, "planned_order_date": order_date,
                            "planned_arrival": arrival, "days_late": late})
                planned.append({"material_id": mat, "offer_id": offer.offer_id, "supplier_id": offer.supplier_id, "qty": qty, "order_date": order_date,
                                "expected_date": arrival, "need_date": first_short, "days_late": late, "peak_deficit": peak})
        row["status"] = "Shortage" if peak > EPS and any(r["state"] != "Covered" for r in line_rows if r["material_id"] == mat) else (
            "Below safety stock" if usable < -EPS or peak > EPS else "OK")
        summary.append(row)
    S = pd.DataFrame(summary); LS = pd.DataFrame(line_rows, columns=["order_id", "material_id", "process_code", "need_ts", "need_basis", "qty_gross", "qty_open", "short_qty", "state"])
    PL = pd.DataFrame(planned, columns=["material_id", "offer_id", "supplier_id", "qty", "order_date", "expected_date", "need_date", "days_late", "peak_deficit"])
    # order readiness
    rd = []
    for oid, g in LS.groupby("order_id"):
        bad = g[g.state != "Covered"]
        status = "Ready" if bad.empty else ("Delayed supply" if (bad.state == "Delayed supply").all() else "Shortage")
        rd.append({"order_id": oid, "readiness": status, "short_materials": ", ".join(sorted(set(bad.material_id))),
                   "deficit_by_material": {m: float(v) for m, v in bad.groupby("material_id").short_qty.sum().items()}})
    R = pd.DataFrame(rd, columns=["order_id", "readiness", "short_materials", "deficit_by_material"])
    # alerts
    for r in S.itertuples():
        if r.status == "Shortage":
            n = LS[(LS.material_id == r.material_id) & (LS.state != "Covered")].order_id.nunique()
            alerts.append(("error", f"Material shortage: {r.material_id} short by {r.peak_deficit:,.0f} kg for {n} order(s); first needed {r.first_shortage:%d %b %Y}."))
        if r.status in ("Shortage", "Below safety stock") and r.days_late > 0.5:
            alerts.append(("warning", f"Delayed supply: a purchase order placed now for {r.material_id} would arrive {r.days_late:.0f} day(s) after the first need ({r.first_shortage:%d %b %Y})."))
        if r.available < r.safety_stock - EPS:
            alerts.append(("warning", f"{r.material_id} is below safety stock ({r.available:,.0f} available vs {r.safety_stock:,.0f})."))
    if len(pos):
        for r in pos[pos.status.isin(["Created", "In Transit"])].itertuples():
            if pd.Timestamp(r.expected_date) < as_of: alerts.append(("warning", f"Purchase order {r.po_id} ({r.material_id}) is overdue: expected {pd.Timestamp(r.expected_date):%d %b %Y}."))
            late = LS[(LS.material_id == r.material_id) & (LS.state == "Delayed supply")]
            if len(late): alerts.append(("warning", f"Delayed supply: PO {r.po_id} for {r.material_id} arrives {pd.Timestamp(r.expected_date):%d %b} after {late.order_id.nunique()} order(s) need it."))
    seen, uniq = set(), []
    for a in alerts:
        if a[1] not in seen: seen.add(a[1]); uniq.append(a)
    return {"summary": S, "lines": LS, "planned": PL, "readiness": R, "alerts": uniq}
