"""Dataset validation. A replacement dataset is activated only if it has no ERROR-level issue."""
import pandas as pd
from .preprocessing import build_machine_process_map

REQUIRED = {
    "machine": ["Code", "Machine Name", "Color", "MinSpeed", "Ratio Speed", "SetupTime"],
    "process": ["Code", "Process"], "routing": ["No", "Routing"], "width": ["No", "Tipe Press Roll", "Lebar Bahan"],
    "product": ["No", "Lebar Bahan", "Jumlah Warna", "Routing"],
    "order": ["No", "Prioritas", "Tipe Produk", "Running Meter", "InDate", "Deadline"],
}
KEYS = {"machine": "Code", "process": "Code", "routing": "No", "width": "No", "product": "No", "order": "No"}


def _issue(rows, check, sev, sheet, detail, n):
    rows.append({"Severity": sev, "Check": check, "Workbook": sheet, "Detail": detail, "Records": int(n)})


def validate_dataset(raw):
    rows = []
    for k, cols in REQUIRED.items():
        if k not in raw: _issue(rows, "Missing workbook", "ERROR", k, "Workbook not provided", 1); continue
        miss = [c for c in cols if c not in raw[k].columns]
        if miss: _issue(rows, "Workbook structure", "ERROR", k, f"Missing column(s): {miss}", len(miss))
    if any(r["Check"] in ("Missing workbook", "Workbook structure") for r in rows): return pd.DataFrame(rows)

    for k, key in KEYS.items():
        d = raw[k]
        if d[key].isna().any(): _issue(rows, "Missing IDs", "ERROR", k, f"Empty {key} values", d[key].isna().sum())
        if d[key].duplicated().any(): _issue(rows, "Duplicate identifiers", "ERROR", k, f"Duplicate {key}: {sorted(d[key][d[key].duplicated()].unique())[:5]}", d[key].duplicated().sum())

    def numeric(k, col, cond, msg, allow_na=False):
        v = pd.to_numeric(raw[k][col], errors="coerce"); bad = ~cond(v)
        if allow_na: bad &= ~raw[k][col].isna()
        if bad.any(): _issue(rows, "Invalid numerical values", "ERROR", k, f"{col}: {msg}", bad.sum())
    numeric("machine", "MinSpeed", lambda v: v > 0, "must be a positive number"); numeric("machine", "Ratio Speed", lambda v: v > 0, "must be a positive number")
    numeric("machine", "SetupTime", lambda v: v >= 0, "must be zero or more"); numeric("machine", "Color", lambda v: v > 0, "must be positive when present", allow_na=True)
    numeric("width", "Lebar Bahan", lambda v: v > 0, "must be positive"); numeric("product", "Jumlah Warna", lambda v: v > 0, "must be positive")
    numeric("order", "Running Meter", lambda v: v > 0, "must be positive"); numeric("order", "Prioritas", lambda v: v.isin([1, 2, 3, 4, 5]), "must be a whole number from 1 to 5")

    codes = set(raw["process"].Code)
    bad_ref = [r for r in raw["routing"].Routing.astype(str) if not set(r.split("-")) <= codes]
    if bad_ref: _issue(rows, "Invalid process references", "ERROR", "routing", f"Routing uses unknown process code(s): {bad_ref[:3]}", len(bad_ref))
    mp = build_machine_process_map(raw["machine"], raw["process"])
    used = {p for r in raw["routing"].Routing.astype(str) for p in r.split("-")} & codes
    nomach = sorted(used - set(mp.process_code))
    if nomach: _issue(rows, "Missing machine references", "ERROR", "machine", f"No machine can perform process(es) {nomach} (matched by name)", len(nomach))
    badrt = raw["product"].Routing[~raw["product"].Routing.isin(raw["routing"].No)]
    if len(badrt): _issue(rows, "Broken routing relationships", "ERROR", "product", f"Routing number(s) not in the routing workbook: {sorted(badrt.unique())[:5]}", len(badrt))
    badw = raw["product"]["Lebar Bahan"][~raw["product"]["Lebar Bahan"].isin(raw["width"].No)]
    if len(badw): _issue(rows, "Broken routing relationships", "ERROR", "product", f"Width number(s) not in the width workbook: {sorted(badw.unique())[:5]}", len(badw))
    badp = raw["order"]["Tipe Produk"][~raw["order"]["Tipe Produk"].isin(raw["product"].No)]
    if len(badp): _issue(rows, "Missing order references", "ERROR", "order", f"Product(s) not in the product workbook: {sorted(badp.unique())[:5]}", len(badp))
    try:
        late = pd.to_datetime(raw["order"].Deadline) <= pd.to_datetime(raw["order"].InDate)
        if late.any(): _issue(rows, "Invalid dates", "ERROR", "order", "Deadline is not after InDate", late.sum())
    except Exception: _issue(rows, "Invalid dates", "ERROR", "order", "InDate/Deadline are not valid dates", len(raw["order"]))
    eff = pd.to_numeric(raw["machine"]["MinSpeed"], errors="coerce") * pd.to_numeric(raw["machine"]["Ratio Speed"], errors="coerce")
    if (~(eff > 0)).any(): _issue(rows, "Invalid processing times", "ERROR", "machine", "Effective speed is not positive, so processing time is undefined", (~(eff > 0)).sum())
    if raw["machine"].Color.notna().sum() == 0: _issue(rows, "Printer colour capacity", "WARNING", "machine", "No Color values: the colour-capacity constraint cannot apply", 1)
    return pd.DataFrame(rows, columns=["Severity", "Check", "Workbook", "Detail", "Records"])


def is_valid(issues):
    return issues.empty or not (issues.Severity == "ERROR").any()
