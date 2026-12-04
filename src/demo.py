"""Guided demonstration support. Demos never write to the live database or the source data:
- Demo 1 and 2 are in-memory scheduler runs.
- Demo 3 runs on a throw-away COPY of the database (sandbox) that Reset Demo deletes."""
import pathlib, shutil, tempfile
import pandas as pd
from . import backup as bk, database as db, inventory as inv, procurement as proc
from .planning import run_plan
from .material_planning import compute


def make_sandbox():
    d = pathlib.Path(tempfile.mkdtemp(prefix="aps_demo_")); p = d / "sandbox.db"
    p.write_bytes(bk.database_bytes()); return p


def drop_sandbox(path):
    if path: shutil.rmtree(pathlib.Path(path).parent, ignore_errors=True)


def demo1_plan(raw, settings, rule, selected_orders):
    """Schedule only the chosen orders (the rest are excluded in memory, nothing is saved)."""
    keep = set(selected_orders)
    excl = {int(o): {"status": "Completed"} for o in raw["order"]["No"] if int(o) not in keep}
    return run_plan(raw, settings, rule=rule, order_edits=excl)


def sandbox_materials(raw, plan, path):
    return compute(raw, plan, path=path)


def sandbox_reduce_stock(material_id, new_on_hand, path):
    return inv.record_adjustment(material_id, new_on_hand, "demo: stock reduced after a spill", path=path)


def sandbox_generate_po(mv, path):
    return proc.persist_planned(mv["planned"], mv["as_of"], {"demo": True}, path=path)


def sandbox_receive(po_id, path, when):
    proc.set_status(po_id, "Created", path=path); proc.set_status(po_id, "In Transit", path=path)
    proc.set_status(po_id, "Received", received_date=when, path=path)
