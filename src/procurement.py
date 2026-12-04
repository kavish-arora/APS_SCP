"""Purchase-order lifecycle: Planned -> Created -> In Transit -> Received (or Cancelled).
Planned orders are DERIVED from MRP and carry lineage. Receiving a PO posts an inventory RECEIPT in the same transaction,
so stock, MRP, readiness and every page see the same numbers."""
import json
import pandas as pd
from . import database as db
from .database import connect

NEXT = {"Planned": ["Created", "Cancelled"], "Created": ["In Transit", "Cancelled"], "In Transit": ["Received", "Cancelled"], "Received": [], "Cancelled": []}


def purchase_orders(path=None):
    d = db.read_table("purchase_orders", path)
    for c in ("order_date", "expected_date", "received_date"): d[c] = pd.to_datetime(d[c])
    return d


def persist_planned(planned, as_of, lineage_extra=None, path=None):
    """Replace un-edited Planned orders with the current MRP recommendations. Edited, firm and received orders are never touched."""
    n = 0
    with connect(path) as c:
        kept = {r[0] for r in c.execute("SELECT material_id FROM purchase_orders WHERE status='Planned' AND edited=1")}
        c.execute("DELETE FROM purchase_orders WHERE status='Planned' AND edited=0")
        for r in planned.itertuples():
            if r.material_id in kept: continue
            lin = json.dumps({"source": "MRP", "as_of": str(pd.Timestamp(as_of)), "peak_deficit": float(r.peak_deficit), "need_date": str(r.need_date), **(lineage_extra or {})})
            c.execute("INSERT INTO purchase_orders (material_id, offer_id, supplier_id, qty, order_date, expected_date, status, origin, data_source, lineage, created) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (r.material_id, r.offer_id, r.supplier_id, float(r.qty), pd.Timestamp(r.order_date).isoformat(), pd.Timestamp(r.expected_date).isoformat(),
                       "Planned", "MRP_PLANNED", "DERIVED", lin, db._now())); n += 1
    return n


def create_manual(material_id, offer_id, supplier_id, qty, order_date, expected_date, path=None):
    if not qty > 0: raise ValueError("Quantity must be positive.")
    if pd.Timestamp(expected_date) < pd.Timestamp(order_date): raise ValueError("Expected date cannot precede the order date.")
    with connect(path) as c:
        c.execute("INSERT INTO purchase_orders (material_id, offer_id, supplier_id, qty, order_date, expected_date, status, origin, data_source, edited, created) VALUES (?,?,?,?,?,?,?,?,?,1,?)",
                  (material_id, offer_id, supplier_id, float(qty), pd.Timestamp(order_date).isoformat(), pd.Timestamp(expected_date).isoformat(), "Created", "USER_CREATED", "USER_CREATED", db._now()))
        return c.execute("SELECT last_insert_rowid()").fetchone()[0]


def update(po_id, qty=None, offer=None, expected_date=None, order_date=None, path=None):
    """Edit an open order (Planned/Created/In Transit). Marks it edited so MRP regeneration will not overwrite it."""
    with connect(path) as c:
        r = c.execute("SELECT status, order_date FROM purchase_orders WHERE po_id=?", (int(po_id),)).fetchone()
        if r is None: raise ValueError("Unknown purchase order")
        if r[0] in ("Received", "Cancelled"): raise ValueError(f"A {r[0]} purchase order cannot be edited.")
        sets, vals = ["edited=1"], []
        if qty is not None:
            if not qty > 0: raise ValueError("Quantity must be positive.")
            sets.append("qty=?"); vals.append(float(qty))
        if offer is not None: sets += ["offer_id=?", "supplier_id=?"]; vals += [offer["offer_id"], offer["supplier_id"]]
        if order_date is not None: sets.append("order_date=?"); vals.append(pd.Timestamp(order_date).isoformat())
        if expected_date is not None:
            od = pd.Timestamp(order_date) if order_date is not None else pd.Timestamp(r[1])
            if pd.Timestamp(expected_date) < od: raise ValueError("Expected date cannot precede the order date.")
            sets.append("expected_date=?"); vals.append(pd.Timestamp(expected_date).isoformat())
        c.execute(f"UPDATE purchase_orders SET {', '.join(sets)} WHERE po_id=?", [*vals, int(po_id)])


def set_status(po_id, new_status, received_qty=None, received_date=None, path=None):
    with connect(path) as c:
        r = c.execute("SELECT status, material_id, qty FROM purchase_orders WHERE po_id=?", (int(po_id),)).fetchone()
        if r is None: raise ValueError("Unknown purchase order")
        if new_status not in NEXT[r[0]]: raise ValueError(f"Cannot move a {r[0]} purchase order to {new_status}.")
        if new_status == "Received":
            q = float(received_qty if received_qty is not None else r[2])
            if not q > 0: raise ValueError("Received quantity must be positive.")
            ts = pd.Timestamp(received_date).isoformat() if received_date is not None else db._now()
            c.execute("UPDATE purchase_orders SET status='Received', received_qty=?, received_date=?, edited=1 WHERE po_id=?", (q, ts, int(po_id)))
            c.execute("INSERT INTO inventory_transactions (ts, material_id, kind, qty_delta, ref, note) VALUES (?,?,?,?,?,?)",
                      (ts, r[1], "RECEIPT", q, f"PO {po_id}", "purchase order receipt"))
        else:
            c.execute("UPDATE purchase_orders SET status=?, edited=1 WHERE po_id=?", (new_status, int(po_id)))
