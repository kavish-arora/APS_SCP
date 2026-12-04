"""Stock position and stock movements. Opening stock lives on the SIMULATED material record and is never edited;
every real change is an inventory transaction (USER_CREATED) or a reservation, so lineage stays clear.
on_hand = opening + sum(transactions); reserved = outstanding reservations; available = on_hand - reserved."""
import numpy as np
import pandas as pd
from . import database as db
from .database import connect


def stock_table(materials, tx, reservations, bom=None):
    m = materials.copy()
    delta = tx.groupby("material_id").qty_delta.sum() if len(tx) else pd.Series(dtype=float)
    by_kind = tx.pivot_table(index="material_id", columns="kind", values="qty_delta", aggfunc="sum").reindex(m.material_id) if len(tx) else pd.DataFrame(index=m.material_id)
    m["receipts"] = m.material_id.map(by_kind.get("RECEIPT", pd.Series(dtype=float))).fillna(0.0).values
    m["adjustments"] = m.material_id.map(by_kind.get("ADJUSTMENT", pd.Series(dtype=float))).fillna(0.0).values
    m["issued"] = -m.material_id.map(by_kind.get("ISSUE", pd.Series(dtype=float))).fillna(0.0).values
    m["on_hand"] = m.opening_stock + m.material_id.map(delta).fillna(0.0)
    out = (reservations.reserved_qty - reservations.issued_qty).clip(lower=0) if len(reservations) else pd.Series(dtype=float)
    res = pd.Series(out.values, index=reservations.material_id).groupby(level=0).sum() if len(reservations) else pd.Series(dtype=float)
    m["reserved"] = m.material_id.map(res).fillna(0.0)
    m["available"] = m.on_hand - m.reserved
    m["status"] = np.select([m.on_hand <= 0, m.available < m.safety_stock, m.available < m.reorder_level],
                            ["Out of Stock", "Critical", "Low Stock"], default="Healthy")
    if bom is not None and len(bom):
        m["used_in"] = m.material_id.map(bom.groupby("material_id").process_code.apply(lambda s: ", ".join(sorted(set(s))))).fillna("")
    return m


def _tx(c, material_id, kind, qty, ref="", note="", ts=None):
    c.execute("INSERT INTO inventory_transactions (ts, material_id, kind, qty_delta, ref, note) VALUES (?,?,?,?,?,?)",
              ((ts or db._now()), material_id, kind, float(qty), ref, note))


def _on_hand(c, material_id):
    o = c.execute("SELECT opening_stock FROM sim_materials WHERE material_id=?", (material_id,)).fetchone()
    if o is None: raise ValueError(f"Unknown material {material_id}")
    return o[0] + c.execute("SELECT COALESCE(SUM(qty_delta),0) FROM inventory_transactions WHERE material_id=?", (material_id,)).fetchone()[0]


def _reserved_out(c, material_id):
    return c.execute("SELECT COALESCE(SUM(MAX(reserved_qty - issued_qty, 0)),0) FROM reservations WHERE material_id=?", (material_id,)).fetchone()[0]


def record_receipt(material_id, qty, ref="manual", note="", ts=None, path=None):
    if not qty > 0: raise ValueError("Receipt quantity must be positive.")
    with connect(path) as c:
        _on_hand(c, material_id); _tx(c, material_id, "RECEIPT", qty, ref, note, ts)


def record_adjustment(material_id, new_on_hand, reason, path=None):
    """Stock count: sets on-hand to the counted value by posting the difference."""
    if new_on_hand < 0: raise ValueError("Counted stock cannot be negative.")
    if not reason.strip(): raise ValueError("An adjustment needs a reason.")
    with connect(path) as c:
        cur = _on_hand(c, material_id); reserved = _reserved_out(c, material_id)
        if new_on_hand < reserved - 1e-9:
            raise ValueError(f"Counted stock {new_on_hand:,.0f} is below the {reserved:,.0f} already reserved; release reservations first.")
        if abs(new_on_hand - cur) < 1e-9: return 0.0
        _tx(c, material_id, "ADJUSTMENT", new_on_hand - cur, "stock count", reason)
        return new_on_hand - cur


def reserve(order_id, material_id, qty, path=None):
    if not qty > 0: raise ValueError("Reservation quantity must be positive.")
    with connect(path) as c:
        avail = _on_hand(c, material_id) - _reserved_out(c, material_id)
        if qty > avail + 1e-9: raise ValueError(f"Only {avail:,.0f} available; cannot reserve {qty:,.0f}.")
        c.execute("INSERT INTO reservations (order_id, material_id, reserved_qty, issued_qty, updated) VALUES (?,?,?,0,?) "
                  "ON CONFLICT(order_id, material_id) DO UPDATE SET reserved_qty = reserved_qty + excluded.reserved_qty, updated = excluded.updated",
                  (int(order_id), material_id, float(qty), db._now()))


def release(order_id, material_id, qty, path=None):
    with connect(path) as c:
        r = c.execute("SELECT reserved_qty, issued_qty FROM reservations WHERE order_id=? AND material_id=?", (int(order_id), material_id)).fetchone()
        if r is None or qty > r[0] - r[1] + 1e-9: raise ValueError("Cannot release more than the outstanding reservation.")
        c.execute("UPDATE reservations SET reserved_qty = reserved_qty - ?, updated=? WHERE order_id=? AND material_id=?", (float(qty), db._now(), int(order_id), material_id))


def issue(order_id, material_id, qty, path=None):
    """Consume material for an order: reduces stock and the order's remaining requirement."""
    if not qty > 0: raise ValueError("Issue quantity must be positive.")
    with connect(path) as c:
        on_hand = _on_hand(c, material_id)
        if qty > on_hand + 1e-9: raise ValueError(f"Only {on_hand:,.0f} on hand; cannot issue {qty:,.0f}.")
        r = c.execute("SELECT reserved_qty, issued_qty FROM reservations WHERE order_id=? AND material_id=?", (int(order_id), material_id)).fetchone()
        outstanding = (r[0] - r[1]) if r else 0.0
        other = _reserved_out(c, material_id) - outstanding
        if on_hand - qty < other - 1e-9: raise ValueError("Issuing this much would use material reserved for other orders.")
        c.execute("INSERT INTO reservations (order_id, material_id, reserved_qty, issued_qty, updated) VALUES (?,?,?,?,?) "
                  "ON CONFLICT(order_id, material_id) DO UPDATE SET issued_qty = issued_qty + excluded.issued_qty, "
                  "reserved_qty = MAX(reserved_qty, issued_qty + excluded.issued_qty), updated = excluded.updated",
                  (int(order_id), material_id, float(qty), float(qty), db._now()))
        _tx(c, material_id, "ISSUE", -qty, f"order {order_id}", "consumption")
