"""Exports and a complete application-state backup (zip)."""
import io, json, sqlite3, tempfile, zipfile, hashlib, pathlib
import pandas as pd
from . import database as db
from .exports import to_excel_bytes


def database_bytes(path=None):
    """Consistent copy of the SQLite file (uses the backup API, safe while the app is running)."""
    src = db.connect(path)
    tmp = pathlib.Path(tempfile.mkdtemp()) / "aps_scp.db"
    dst = sqlite3.connect(tmp); src.backup(dst); dst.close(); src.close()
    return tmp.read_bytes()


def csv(df): return df.to_csv(index=False).encode("utf-8")


def build_backup(tables, settings, dataset_source, path=None):
    """tables: {name: DataFrame} for the current application state."""
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("aps_scp.db", database_bytes(path))
        f.writestr("settings.json", json.dumps(settings, indent=2, default=str))
        for name, df in tables.items(): f.writestr(f"{name}.csv", csv(df))
        f.writestr("state.xlsx", to_excel_bytes({k[:31]: v for k, v in tables.items()}))
        manifest = {"created": db._now(), "dataset_source": dataset_source, "files": list(tables), "note": "Source workbooks are not modified by the application."}
        f.writestr("MANIFEST.json", json.dumps(manifest, indent=2))
    return z.getvalue()
