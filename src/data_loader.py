"""Reads the six source workbooks exactly as supplied. No values are altered."""
import pandas as pd
from .config import RAW_DIR, SOURCE_FILES, SOURCE_SHEETS


class DataLoadError(Exception):
    pass


def _find(key, raw_dir):
    for name in SOURCE_FILES[key]:
        p = raw_dir / name
        if p.exists():
            return p
    raise DataLoadError(f"Missing workbook for {key!r}. Expected one of {SOURCE_FILES[key]} in {raw_dir}")


def _read(path, sheet):
    """Each sheet has a title in row 1 and the header in row 2."""
    try:
        df = pd.read_excel(path, sheet_name=sheet, header=1).dropna(how="all")
    except ValueError as e:
        raise DataLoadError(f"Sheet {sheet!r} not found in {path.name}: {e}")
    df.attrs["file"] = path.name
    df["data_source"] = "REAL_DATASET"
    return df


def load_raw(raw_dir=RAW_DIR):
    """Return {key: DataFrame} with original columns plus data_source."""
    return {k: _read(_find(k, raw_dir), SOURCE_SHEETS[k]) for k in SOURCE_FILES}


def check_width_workbook_copies(raw_dir=RAW_DIR):
    """4-Width.xlsx also contains copies of the other five sheets; report whether they match."""
    wb = _find("width", raw_dir)
    report = {}
    for k in SOURCE_FILES:
        if k == "width":
            continue
        a = _read(_find(k, raw_dir), SOURCE_SHEETS[k]).reset_index(drop=True)
        try:
            b = _read(wb, SOURCE_SHEETS[k]).reset_index(drop=True)
            report[k] = bool(a.equals(b))
        except DataLoadError:
            report[k] = None
    return report


def canonical_names():
    return {k: v[0] for k, v in SOURCE_FILES.items()}


def match_upload_key(filename):
    """Which workbook an uploaded file is, from its leading number (1-Machine, 2-Process, ...)."""
    n = filename.strip()[:1]
    keys = list(SOURCE_FILES)
    return keys[int(n) - 1] if n.isdigit() and 1 <= int(n) <= 6 else None


def load_from_uploads(files):
    """files: {filename: bytes}. Writes them to a temp folder under canonical names and loads them. Raises DataLoadError."""
    import tempfile, pathlib
    tmp = pathlib.Path(tempfile.mkdtemp()); got = {}
    for name, data in files.items():
        k = match_upload_key(name)
        if k is None: raise DataLoadError(f"Cannot tell which workbook {name!r} is; names must start with 1- to 6- (e.g. 1-Machine.xlsx).")
        if k in got: raise DataLoadError(f"Two files were uploaded for the {k} workbook.")
        (tmp / canonical_names()[k]).write_bytes(data); got[k] = name
    missing = [k for k in SOURCE_FILES if k not in got]
    if missing: raise DataLoadError(f"Missing workbook(s): {missing}. All six are required.")
    return load_raw(tmp), tmp
