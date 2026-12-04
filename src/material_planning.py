"""One shared computation for Inventory, MRP, Procurement, Production Orders and the dashboard:
orders -> requirement lines -> stock position -> MRP -> readiness. Always computed from the same database and plan."""
import pandas as pd
from . import database as db
from . import inventory as inv
from . import bom as bom_mod
from . import mrp as mrp_mod
from . import procurement as proc


def compute(raw, plan, as_of=None, include_safety=True, path=None):
    mats, bom, offers = db.read_table("sim_materials", path), db.read_table("sim_bom", path), db.read_table("sim_supplier_offers", path)
    tx, res = db.read_table("inventory_transactions", path), db.read_table("reservations", path)
    pos = proc.purchase_orders(path)
    as_of = pd.Timestamp(as_of) if as_of is not None else plan["calendar"].plan_start
    stock = inv.stock_table(mats, tx, res, bom)
    lines = bom_mod.requirement_lines(plan["tables"]["orders_all"], plan["tables"]["products"], raw["routing"], raw["width"], bom, plan["schedule"], res)
    m = mrp_mod.run_mrp(lines, stock, offers, pos, as_of, include_safety)
    return {**m, "stock": stock, "req_lines": lines, "pos": pos, "offers": offers, "bom": bom, "as_of": as_of, "reservations": res, "transactions": tx}
