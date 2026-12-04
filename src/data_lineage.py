"""Lineage: where every application field comes from. Original workbook values are never altered."""
import pandas as pd

ROWS = [
    ("machine", "Code, Machine Name", "machine_code, name", "copied", "REAL_DATASET"),
    ("machine", "Color", "printer colour capacity", "used only for printers with a valid value; meaning is a modelling assumption", "REAL_DATASET"),
    ("machine", "MinSpeed x Ratio Speed", "effective speed", "product; unit unverified (setting, default m/min)", "REAL_DATASET (derived)"),
    ("machine", "SetupTime", "setup minutes", "copied; minutes (supported by the associated paper)", "REAL_DATASET"),
    ("machine + process", "Machine Name, Process", "machine-process eligibility", "name matching via alias table; no key exists in the workbooks", "DERIVED"),
    ("routing", "Routing", "operation sequence", "split on '-'; order is precedence", "REAL_DATASET (derived)"),
    ("product", "Lebar Bahan, Jumlah Warna, Routing", "width_no, colours, routing_no", "copied", "REAL_DATASET"),
    ("width", "Lebar Bahan", "film width", "used in material area; unit (mm) is an assumption", "REAL_DATASET"),
    ("order", "Prioritas", "priority_raw", "preserved unchanged", "REAL_DATASET"),
    ("order", "Prioritas", "priority_assigned, priority_level, urgency_rank", "application scale 5 Critical .. 1 Lowest, starts equal to the original value", "DERIVED"),
    ("order", "Running Meter", "quantity", "copied; edits stored separately with the original kept", "REAL_DATASET"),
    ("order", "InDate, Deadline", "release_date, due_date", "copied", "REAL_DATASET"),
    ("order + machine", "Running Meter, speed, SetupTime", "operation duration (minutes)", "run / (speed x factor) + setup", "DERIVED"),
    ("simulated", "sim_materials, sim_bom, sim_supplier_offers", "material master, BOM, supplier offers", "generated demonstration records, capped at 15%", "SIMULATED"),
    ("derived", "orders x BOM x schedule", "material requirements, MRP, planned purchase orders", "calculated with lineage; not observations", "DERIVED"),
]


def lineage_table():
    return pd.DataFrame(ROWS, columns=["Source", "Original field(s)", "Application field", "Rule", "Origin tag"])
