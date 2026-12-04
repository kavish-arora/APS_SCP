import math
import pandas as pd
import pytest
from src import database as db, inventory as inv, procurement as proc, data_registry as reg
from src.data_loader import load_raw
from src.settings import PlanningSettings
from src.planning import run_plan
from src.material_planning import compute
from src.orders import routing_steps

RAW = load_raw(); S = PlanningSettings()
PS = pd.Timestamp(RAW["order"]["InDate"].min())
W = RAW["width"].set_index("No")["Lebar Bahan"]
PRODUCTS = RAW["product"].rename(columns={"No": "product_id", "Lebar Bahan": "width_no", "Jumlah Warna": "colors", "Routing": "routing_no"})


def plan(extra_uo=None):
    uo = extra_uo if extra_uo is not None else db.user_orders()
    return run_plan(RAW, S, "FCFS", user_orders=uo if len(uo) else None)


def expected_qty(product, meters):
    p = PRODUCTS.set_index("product_id").loc[product]; area = meters * W[p.width_no] / 1000
    steps = routing_steps(product, PRODUCTS, RAW["routing"]); out = {}
    for b in db.read_table("sim_bom").itertuples():
        if b.process_code in steps: out[b.material_id] = out.get(b.material_id, 0) + area * b.rate_kg * (p.colors if b.basis == "PER_M2_PER_COLOUR" else 1)
    return out


def test_requirements_match_hand_calculation(tmpdb):
    oid = db.add_user_order(12, 200000, 5, PS + pd.Timedelta(days=5), PS + pd.Timedelta(days=15))
    r = compute(RAW, plan())
    got = r["req_lines"][r["req_lines"].order_id == oid].groupby("material_id").qty_gross.sum()
    exp = expected_qty(12, 200000)
    assert set(got.index) == set(exp) and all(abs(got[m] - exp[m]) < 1e-6 for m in exp)
    assert set(r["req_lines"][r["req_lines"].order_id == oid].need_basis) == {"order release date (not scheduled)"}

def test_need_dates_follow_the_schedule(tmpdb):
    pl = plan(); r = compute(RAW, pl)
    l = r["req_lines"].iloc[0]; s = pl["schedule"]
    start = s[(s.order_id == l.order_id) & (s.process_code == l.process_code)].start_time.iloc[0]
    assert l.need_ts == start and l.need_basis == "scheduled operation start"

def test_gross_net_safety_formula(tmpdb):
    r = compute(RAW, plan()); s = r["summary"].set_index("material_id")
    for m, row in s.iterrows():
        usable = row.on_hand - row.reserved - row.safety_stock
        assert abs(row.net_requirement - max(0, row.gross_requirement - row.reserved_cover - usable - row.scheduled_receipts)) < 1e-6
    assert s.loc["RM-PET", "net_requirement"] == 0 and s.loc["RM-PE", "net_requirement"] > 0
    off = compute(RAW, plan(), include_safety=False)["summary"].set_index("material_id")
    assert off.loc["RM-RESIN", "net_requirement"] < s.loc["RM-RESIN", "net_requirement"]             # safety stock raises the need

def test_planned_po_respects_lot_size_lead_time_and_lineage(tmpdb):
    r = compute(RAW, plan()); p = r["planned"].set_index("material_id")
    for m, row in p.iterrows():
        lot = r["offers"].set_index("offer_id").loc[row.offer_id, "lot_size"]
        assert row.qty % lot == 0 and row.qty >= row.peak_deficit and row.expected_date > row.order_date
    n = proc.persist_planned(r["planned"], r["as_of"])
    pos = proc.purchase_orders()
    assert n == len(p) and set(pos.status) == {"Planned"} and set(pos.data_source) == {"DERIVED"} and pos.lineage.str.contains("MRP").all()
    assert reg.status()["simulated"] == 17                                                           # derived records never count as simulated

def test_regeneration_replaces_unedited_but_keeps_edited_planned_orders(tmpdb):
    r = compute(RAW, plan()); proc.persist_planned(r["planned"], r["as_of"])
    po = proc.purchase_orders().iloc[0]; proc.update(po.po_id, qty=po.qty + 5000)
    proc.persist_planned(r["planned"], r["as_of"]); after = proc.purchase_orders()
    assert len(after) == len(r["planned"]) and after.set_index("po_id").loc[po.po_id, "qty"] == po.qty + 5000

def test_reservation_covers_requirement_and_issue_consumes_stock(tmpdb):
    pl = plan(); r0 = compute(RAW, pl)
    oid = int(r0["req_lines"][r0["req_lines"].material_id == "RM-PET"].order_id.iloc[0])
    need = r0["req_lines"][(r0["req_lines"].order_id == oid) & (r0["req_lines"].material_id == "RM-PET")].qty_gross.sum()
    inv.reserve(oid, "RM-PET", need)
    r1 = compute(RAW, pl); s0, s1 = r0["stock"].set_index("material_id").loc["RM-PET"], r1["stock"].set_index("material_id").loc["RM-PET"]
    assert s1.reserved == need and s1.available == s0.available - need and s1.on_hand == s0.on_hand
    with pytest.raises(ValueError, match="cannot reserve"): inv.reserve(oid, "RM-PET", 10 ** 9)
    inv.issue(oid, "RM-PET", need)
    r2 = compute(RAW, pl); s2 = r2["stock"].set_index("material_id").loc["RM-PET"]
    assert abs(s2.on_hand - (s0.on_hand - need)) < 1e-6 and s2.reserved == 0
    assert r2["req_lines"][(r2["req_lines"].order_id == oid) & (r2["req_lines"].material_id == "RM-PET")].qty_remaining.sum() < 1e-6

def test_stock_adjustment_rules_and_status(tmpdb):
    with pytest.raises(ValueError, match="reason"): inv.record_adjustment("RM-ADH", 5, " ")
    inv.record_adjustment("RM-ADH", 0, "write-off"); st = compute(RAW, plan())["stock"].set_index("material_id")
    assert st.loc["RM-ADH", "status"] == "Out of Stock" and st.loc["RM-PE", "status"] == "Critical" and st.loc["RM-RESIN", "status"] == "Low Stock" and st.loc["RM-PET", "status"] == "Healthy"
    inv.reserve(1, "RM-PET", 400000)
    with pytest.raises(ValueError, match="below the"): inv.record_adjustment("RM-PET", 100, "count")

def test_po_status_flow_and_double_receipt_blocked(tmpdb):
    po = proc.create_manual("RM-INK", "O1", "SUP-A", 5000, PS, PS + pd.Timedelta(days=14))
    with pytest.raises(ValueError): proc.set_status(po, "Received")
    proc.set_status(po, "In Transit"); on0 = compute(RAW, plan())["stock"].set_index("material_id").loc["RM-INK", "on_hand"]
    proc.set_status(po, "Received", received_date=PS + pd.Timedelta(days=15))
    assert compute(RAW, plan())["stock"].set_index("material_id").loc["RM-INK", "on_hand"] == on0 + 5000
    with pytest.raises(ValueError): proc.set_status(po, "Received")
    with pytest.raises(ValueError, match="cannot be edited"): proc.update(po, qty=1)

def test_scheduled_receipt_before_need_covers_and_after_need_is_delayed_supply(tmpdb):
    pl = plan(); r = compute(RAW, pl); first = r["summary"].set_index("material_id").loc["RM-RESIN", "first_shortage"]
    big = 400000
    early = proc.create_manual("RM-RESIN", "O6", "SUP-C", big, PS, first - pd.Timedelta(days=1))
    s_early = compute(RAW, pl)["summary"].set_index("material_id").loc["RM-RESIN"]
    assert s_early.scheduled_receipts == big and s_early.status == "OK"
    proc.set_status(early, "Cancelled")
    late = proc.create_manual("RM-RESIN", "O6", "SUP-C", big, PS, first + pd.Timedelta(days=10))
    r2 = compute(RAW, pl)
    assert (r2["lines"][r2["lines"].material_id == "RM-RESIN"].state == "Delayed supply").any()
    assert any("Delayed supply: PO" in a[1] for a in r2["alerts"])

def test_full_workflow_order_to_receipt_to_readiness(tmpdb):
    # 1 create a production order
    oid = db.add_user_order(18, 300000, 5, PS + pd.Timedelta(days=2), PS + pd.Timedelta(days=20))
    # 2 its material requirements
    r = compute(RAW, plan()); mine = r["req_lines"][r["req_lines"].order_id == oid]
    exp = expected_qty(18, 300000); got = mine.groupby("material_id").qty_gross.sum()
    assert all(abs(got[m] - exp[m]) < 1e-6 for m in exp) and set(got.index) == set(exp)
    # 3 a raw-material shortage: count PET stock down so the new order cannot be served
    inv.record_adjustment("RM-PET", 60000, "cycle count after spill")
    r = compute(RAW, plan()); rd = r["readiness"].set_index("order_id")
    assert rd.loc[oid, "readiness"] == "Shortage" and "RM-PET" in rd.loc[oid, "short_materials"] and rd.loc[oid, "deficit_by_material"]["RM-PET"] > 0
    before_pet = r["summary"].set_index("material_id").loc["RM-PET"]; assert before_pet.status == "Shortage"
    # 4 generate a planned purchase order
    n = proc.persist_planned(r["planned"], r["as_of"]); pos = proc.purchase_orders()
    po = pos[pos.material_id == "RM-PET"].iloc[0]; assert n >= 1 and po.status == "Planned" and po.qty >= before_pet.peak_deficit
    # firm it up; while in transit the supply is counted as an expected receipt
    proc.set_status(po.po_id, "Created"); proc.set_status(po.po_id, "In Transit")
    mid = compute(RAW, plan()); assert mid["summary"].set_index("material_id").loc["RM-PET", "scheduled_receipts"] == po.qty
    on_hand_before = mid["stock"].set_index("material_id").loc["RM-PET", "on_hand"]
    # 5 record the receipt
    proc.set_status(po.po_id, "Received", received_date=PS)
    # 6 available inventory updates
    after = compute(RAW, plan()); st = after["stock"].set_index("material_id").loc["RM-PET"]
    assert st.on_hand == on_hand_before + po.qty and st.available == st.on_hand - st.reserved
    # 7 availability and readiness recalculated
    s = after["summary"].set_index("material_id").loc["RM-PET"]
    assert s.status == "OK" and s.peak_deficit == 0 and s.scheduled_receipts == 0
    rd2 = after["readiness"].set_index("order_id").loc[oid]
    assert "RM-PET" not in rd2.short_materials and rd2.readiness == "Shortage"                 # PET fixed; ink, PE film and resin still short
    assert not any("RM-PET" in a[1] and "shortage" in a[1].lower() for a in after["alerts"])
    # receive the remaining planned purchase orders: the order becomes ready
    for other in proc.purchase_orders().query("status == 'Planned'").po_id:
        proc.set_status(other, "Created"); proc.set_status(other, "In Transit"); proc.set_status(other, "Received", received_date=PS)
    final = compute(RAW, plan())
    assert final["readiness"].set_index("order_id").loc[oid, "readiness"] == "Ready"
    assert final["summary"].status.eq("OK").all() and not [a for a in final["alerts"] if a[0] == "error"]
    assert reg.status()["simulated"] == 17 and reg.status()["within_cap"]
