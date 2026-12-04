import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pandas as pd
from src.data_loader import load_raw, check_width_workbook_copies
from src.preprocessing import build_all

RAW = load_raw()

def test_all_six_load_with_expected_rows():
    assert {k: len(v) for k, v in RAW.items()} == {"machine": 15, "process": 6, "routing": 7, "width": 7, "product": 26, "order": 59}
    assert all((v.data_source == "REAL_DATASET").all() for v in RAW.values())

def test_width_workbook_copies_match():
    assert all(v is True for v in check_width_workbook_copies().values())

def test_keys_unique_and_references_valid():
    assert RAW["machine"].Code.is_unique and RAW["order"].No.is_unique
    assert set(RAW["order"]["Tipe Produk"]) <= set(RAW["product"].No)
    assert set(RAW["product"]["Routing"]) <= set(RAW["routing"].No)
    assert set(RAW["product"]["Lebar Bahan"]) <= set(RAW["width"].No)
    codes = set(RAW["process"].Code)
    for r in RAW["routing"].Routing:
        assert set(r.split("-")) <= codes

def test_priority_original_preserved_and_app_field_follows_frozen_scale():
    t = build_all(RAW, "HIGHER_IS_MORE_URGENT")["orders"]
    assert (t.priority_raw.values == RAW["order"]["Prioritas"].values).all()          # original untouched
    assert (t.priority_assigned == t.priority_raw).all()                              # application field starts equal
    names = {5: "Critical", 4: "High", 3: "Medium", 2: "Low", 1: "Lowest"}
    assert all(names[a] == l for a, l in zip(t.priority_assigned, t.priority_level))
    assert (t.urgency_rank == 6 - t.priority_assigned).all()

def test_default_settings_use_frozen_convention_and_overrides_leave_raw_alone():
    from src.settings import PlanningSettings
    assert PlanningSettings().priority_convention == "HIGHER_IS_MORE_URGENT"
    oid = int(RAW["order"].No.iloc[0]); raw0 = int(RAW["order"].Prioritas.iloc[0])
    t = build_all(RAW, "HIGHER_IS_MORE_URGENT", priority_overrides={oid: 5})["orders"].set_index("order_id")
    assert t.loc[oid, "priority_assigned"] == 5 and t.loc[oid, "priority_raw"] == raw0

def test_every_routing_step_has_a_feasible_machine():
    ops = build_all(RAW)["operations"]
    g = ops[ops.feasible].groupby(["order_id", "op_seq"]).size()
    assert len(g) == ops.groupby(["order_id", "op_seq"]).ngroups

def test_colour_rule_toggle():
    on = build_all(RAW)["operations"]; off = build_all(RAW, enforce_colour_limit=False)["operations"]
    assert (~on.feasible).any() and off.feasible.all()
    assert (on.duration_minutes > 0).all()

def test_lineage_table_covers_priority_and_simulated_data():
    from src.data_lineage import lineage_table
    t = lineage_table(); assert {"REAL_DATASET", "SIMULATED", "DERIVED"} <= set(t["Origin tag"].str.split(" ").str[0])
    assert (t["Application field"] == "priority_raw").any()
