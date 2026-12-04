import copy, io, zipfile, sqlite3
import numpy as np, pandas as pd, pytest
from src.data_loader import load_raw, load_from_uploads, DataLoadError, canonical_names
from src import validation as val, backup as bk
from src.config import RAW_DIR

RAW = load_raw()

def mod(edits=None):
    r = {k: v.copy() for k, v in RAW.items()}
    for (sheet, col, idx), v in (edits or {}).items(): r[sheet].loc[idx, col] = v
    return r

def checks(r): return set(val.validate_dataset(r).Check)

def test_original_dataset_is_valid():
    iss = val.validate_dataset(RAW); assert val.is_valid(iss) and iss.empty

def test_each_mandatory_check_detects_its_fault():
    assert "Missing IDs" in checks(mod({("machine", "Code", 2): np.nan}))
    r = mod({("order", "No", 1): 1}); assert "Duplicate identifiers" in checks(r)
    assert "Invalid numerical values" in checks(mod({("machine", "MinSpeed", 0): -5}))
    assert "Invalid numerical values" in checks(mod({("order", "Prioritas", 0): 9}))
    assert "Invalid processing times" in checks(mod({("machine", "Ratio Speed", 0): 0}))
    assert "Invalid process references" in checks(mod({("routing", "Routing", 0): "P1-P9"}))
    assert "Broken routing relationships" in checks(mod({("product", "Routing", 0): 99}))
    assert "Missing order references" in checks(mod({("order", "Tipe Produk", 0): 999}))
    r = mod(); r["machine"] = r["machine"][~r["machine"]["Machine Name"].str.contains("Bag", case=False)]
    assert "Missing machine references" in checks(r)
    assert "Invalid dates" in checks(mod({("order", "Deadline", 0): pd.Timestamp("2000-01-01")}))

def test_structure_errors_block_early():
    r = {k: v.copy() for k, v in RAW.items()}; r["order"] = r["order"].drop(columns=["Running Meter"])
    iss = val.validate_dataset(r); assert not val.is_valid(iss) and "Workbook structure" in set(iss.Check)
    del r["machine"]; assert "Missing workbook" in set(val.validate_dataset(r).Check)

def _files(skip=None):
    return {p.name: p.read_bytes() for p in sorted(RAW_DIR.glob("*.xlsx")) if skip is None or not p.name.startswith(skip)}

def test_upload_requires_all_six_and_recognises_names():
    raw, _ = load_from_uploads(_files()); assert {k: len(v) for k, v in raw.items()} == {k: len(v) for k, v in RAW.items()}
    with pytest.raises(DataLoadError, match="Missing workbook"): load_from_uploads(_files(skip="3"))
    with pytest.raises(DataLoadError, match="Cannot tell"): load_from_uploads({**_files(skip="3"), "mystery.xlsx": b"x"})

def test_backup_zip_contains_state_and_a_readable_database(tmpdb):
    z = zipfile.ZipFile(io.BytesIO(bk.build_backup({"orders": pd.DataFrame({"a": [1]})}, {"x": 1}, "original source")))
    assert {"aps_scp.db", "settings.json", "orders.csv", "state.xlsx", "MANIFEST.json"} <= set(z.namelist())
    open("/tmp/_bk.db", "wb").write(z.read("aps_scp.db"))
    n = sqlite3.connect("/tmp/_bk.db").execute("SELECT COUNT(*) FROM sim_materials").fetchone()[0]; assert n == 5
