"""Application-level conventions. Nothing here is a dataset-defined attribute."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"
UPLOAD_DIR = ROOT / "data" / "uploaded"      # validated replacement workbooks; source files in data/raw are never modified

# Accepted file names per workbook (the brief uses spaces, the Mendeley download uses underscores).
SOURCE_FILES = {
    "machine": ["1-Machine.xlsx"],
    "process": ["2-Process.xlsx"],
    "routing": ["3-Routing.xlsx"],
    "width": ["4-Width.xlsx"],
    "product": ["5-Product Type.xlsx", "5-Product_Type.xlsx"],
    "order": ["6-Data Order.xlsx", "6-Data_Order.xlsx"],
}
# Sheet to read in each workbook (4-Width.xlsx also holds copies of all six sheets).
SOURCE_SHEETS = {
    "machine": "1-Machine", "process": "2-Process", "routing": "3-Routing",
    "width": "4-Width", "product": "5-Product Type", "order": "6-Data Order",
}

# --- Priority convention (FROZEN, application level) ----------------------
# The workbooks do not document the direction of the original "Prioritas" scale (inspected: sheet text, comments,
# document properties, hidden content). priority_raw therefore keeps the original value untouched. The application
# field priority_assigned uses the scale below and is initialised equal to priority_raw; that identity start is an
# application decision, not a claim about what the dataset's authors meant. Users may change priority_assigned.
PRIORITY_LEVELS = {5: "Critical", 4: "High", 3: "Medium", 2: "Low", 1: "Lowest"}
PRIORITY_COLOURS = {"Critical": "#D9534F", "High": "#F0803C", "Medium": "#F2C94C", "Low": "#1769AA", "Lowest": "#9AA5B1"}
PRIORITY_ORDER = ["Critical", "High", "Medium", "Low", "Lowest"]
PRIORITY_CONVENTIONS = {"HIGHER_IS_MORE_URGENT": "Application scale: 5 Critical (highest), 4 High, 3 Medium, 2 Low, 1 Lowest"}
DEFAULT_PRIORITY_CONVENTION = "HIGHER_IS_MORE_URGENT"
PRIORITY_BANDS = {6 - v: n for v, n in PRIORITY_LEVELS.items()}   # urgency rank (1 = most urgent) -> level name


def priority_label(v):
    return f"{int(v)} {PRIORITY_LEVELS[int(v)]}"


# --- Machine to process mapping ------------------------------------------
# The workbooks contain NO machine-to-process key. The only evidence is the wording of
# machine names versus process names. This alias table is the explicit, reviewable rule.
# machine-name keyword -> process-name keyword it implements.
MACHINE_NAME_ALIASES = {
    "printing": "printing",
    "drylaminasi": "dry lamination",   # Indonesian for dry lamination
    "extrusion": "extrusion",
    "sliting": "slitting",             # spelling used in the workbook
    "bag making": "bag making",
}

# Demonstration range for machine capacity adjustments (Resource Management).
CAPACITY_PCT_RANGE = (50, 120)
