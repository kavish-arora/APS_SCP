import sqlite3
import pytest
from src import data_registry as reg, database as db
from src.data_loader import load_raw
from src.simulated_data import MATERIALS

def mat(i): return dict(material_id=f"RM-X{i}", description="extra (simulated)", unit="kg", opening_stock=100, safety_stock=10, reorder_level=20)

def test_seed_is_within_cap_and_all_rows_labelled_simulated(tmpdb):
    st = reg.status()
    assert st["real"] == sum(len(v) for v in load_raw().values()) == 120
    assert st["simulated"] == 17 and st["within_cap"] and abs(st["simulated_pct"] - 100 * 17 / 137) < 1e-9
    for t in db.SIM_TABLES: assert set(db.read_table(t).data_source) == {"SIMULATED"}

def test_percentage_formula_and_headroom(tmpdb):
    assert reg.max_simulated(120) == 21 and reg.within_cap(21, 120) and not reg.within_cap(22, 120)
    assert reg.status()["headroom"] == 4

def test_insert_up_to_cap_then_reject(tmpdb):
    for i in range(4): reg.guarded_insert("sim_materials", [mat(i)])
    assert reg.status()["simulated"] == 21 and reg.status()["within_cap"]
    with pytest.raises(reg.SimulationCapExceeded, match="above the 15% limit"): reg.guarded_insert("sim_materials", [mat(99)])
    assert reg.status()["simulated"] == 21

def test_batch_import_is_all_or_nothing(tmpdb):
    with pytest.raises(reg.SimulationCapExceeded): reg.guarded_insert("sim_materials", [mat(i) for i in range(5)])
    assert reg.status()["simulated"] == 17 and len(db.read_table("sim_materials")) == 5   # nothing partially inserted

def test_direct_sql_cannot_bypass_the_cap(tmpdb):
    for i in range(4): reg.guarded_insert("sim_materials", [mat(i)])
    with db.connect() as c:
        with pytest.raises(sqlite3.IntegrityError, match="SIMULATION_CAP_EXCEEDED"):
            c.execute("INSERT INTO sim_bom (bom_id, process_code, material_id, basis, rate_kg, created) VALUES ('X','P1','RM-INK','PER_M2',0.1,'now')")
        with pytest.raises(sqlite3.IntegrityError, match="SIMULATION_CAP_EXCEEDED"):
            c.execute("INSERT INTO sim_supplier_offers (offer_id, supplier_id, supplier_name, material_id, lead_time_days, lot_size, created) VALUES ('Z','S','S','RM-INK',5,10,'now')")

def test_cannot_mislabel_data_source_or_skip_real_count(tmpdb):
    with db.connect() as c:
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO sim_materials (material_id, description, unit, opening_stock, safety_stock, reorder_level, data_source, created) VALUES ('Q','d','kg',1,1,1,'REAL_DATASET','n')")
        c.execute("DELETE FROM integrity_meta WHERE key='real_records'")
        with pytest.raises(sqlite3.IntegrityError, match="SIMULATION_CAP_EXCEEDED"):                # unknown real count blocks inserts
            c.execute("INSERT INTO sim_materials (material_id, description, unit, opening_stock, safety_stock, reorder_level, created) VALUES ('Q','d','kg',1,1,1,'n')")

def test_deleting_frees_headroom_and_updates_never_change_count(tmpdb):
    reg.guarded_update("sim_materials", "RM-INK", {"safety_stock": 7000})
    assert reg.status()["simulated"] == 17
    reg.guarded_delete("sim_supplier_offers", "O3"); assert reg.status()["simulated"] == 16 and reg.status()["headroom"] == 5

def test_user_created_and_derived_records_are_not_counted(tmpdb):
    from src import inventory as inv, procurement as proc
    import pandas as pd
    before = reg.status()["simulated_pct"]
    inv.record_receipt("RM-INK", 100); inv.reserve(1, "RM-INK", 10)
    proc.create_manual("RM-INK", "O1", "SUP-A", 1000, "2022-09-11", "2022-09-25")
    st = reg.status()
    assert st["user_created"] == 3 and st["simulated_pct"] == before and st["simulated"] == 17

def test_audit_trail_records_origin_and_running_percentage(tmpdb):
    reg.guarded_insert("sim_materials", [mat(1)])
    a = db.read_table("data_audit"); last = a.iloc[-1]
    assert last.action == "INSERT" and last.data_source == "SIMULATED" and last.simulated_after == 18 and abs(last.pct_after - 100 * 18 / 138) < 1e-9
    assert len(a) == 18 and set(a.data_source) == {"SIMULATED"}

def test_reset_reseeds_baseline_only(tmpdb):
    from src.simulated_data import seed_demo
    reg.guarded_insert("sim_materials", [mat(1)]); assert reg.status()["simulated"] == 18
    db.reset_demo(); seed_demo(load_raw())
    assert reg.status()["simulated"] == 17 and len(db.read_table("data_audit")) == 17
