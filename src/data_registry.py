"""Central data-origin registry and the 15% simulated-record cap.

Origins:  REAL_DATASET (source workbooks) | SIMULATED (generated demonstration records, counted against the cap)
          USER_CREATED (entered by the user) | DERIVED (calculated, with lineage; never counted as observations)
Cap:      simulated / (real + simulated) <= 15%.  User-created and derived records are excluded from the denominator so the
          cap cannot be loosened by creating records.  Enforced here BEFORE every insert or batch and again by SQLite
          triggers, so direct writes cannot bypass it."""
import sqlite3
import pandas as pd
from . import database as db
from .database import SIM_TABLES, SIM_CAP_PCT, connect


class SimulationCapExceeded(Exception):
    pass


def set_real_records(n, path=None):
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO integrity_meta VALUES ('real_records', ?)", (int(n),))


def real_records(path=None):
    with connect(path) as c:
        r = c.execute("SELECT value FROM integrity_meta WHERE key='real_records'").fetchone()
    return int(r[0]) if r else 0


def simulated_by_table(path=None):
    with connect(path) as c:
        return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in SIM_TABLES}


def percentage(simulated, real):
    return 100.0 * simulated / (real + simulated) if (real + simulated) else 0.0


def within_cap(simulated, real):
    return 100 * simulated <= SIM_CAP_PCT * (real + simulated)        # integer arithmetic, same test as the triggers


def max_simulated(real):
    n = 0
    while within_cap(n + 1, real): n += 1
    return n


def status(path=None):
    real, per = real_records(path), simulated_by_table(path)
    sim = sum(per.values())
    with connect(path) as c:
        user = (c.execute("SELECT COUNT(*) FROM user_orders").fetchone()[0] + c.execute("SELECT COUNT(*) FROM inventory_transactions").fetchone()[0]
                + c.execute("SELECT COUNT(*) FROM reservations").fetchone()[0]
                + c.execute("SELECT COUNT(*) FROM purchase_orders WHERE data_source='USER_CREATED'").fetchone()[0])
        derived = c.execute("SELECT COUNT(*) FROM purchase_orders WHERE data_source='DERIVED'").fetchone()[0]
    return {"real": real, "simulated": sim, "simulated_by_table": per, "user_created": user, "derived": derived,
            "total_operational": real + sim, "simulated_pct": percentage(sim, real), "cap_pct": SIM_CAP_PCT,
            "within_cap": within_cap(sim, real), "headroom": max_simulated(real) - sim,
            "label": "REAL DATA" if sim == 0 else "REAL + SIMULATED DATA"}


def check_can_add(n_new, path=None):
    """Raises SimulationCapExceeded (with the projected percentage) if adding n_new simulated records breaks the cap."""
    real, sim = real_records(path), sum(simulated_by_table(path).values())
    if not within_cap(sim + n_new, real):
        raise SimulationCapExceeded(
            f"Rejected: adding {n_new} simulated record(s) would make simulated data {percentage(sim + n_new, real):.1f}% of "
            f"{real + sim + n_new} operational records, above the {SIM_CAP_PCT}% limit ({sim} simulated now, room for {max_simulated(real) - sim} more).")


def audit(table, key, action, source, detail="", path=None):
    st = status(path)
    with connect(path) as c:
        c.execute("INSERT INTO data_audit (ts, table_name, record_key, action, data_source, detail, simulated_after, pct_after) VALUES (?,?,?,?,?,?,?,?)",
                  (db._now(), table, str(key), action, source, detail, st["simulated"], st["simulated_pct"]))


KEYS = {"sim_materials": "material_id", "sim_bom": "bom_id", "sim_supplier_offers": "offer_id"}


def guarded_insert(table, rows, path=None, detail="insert"):
    """Insert simulated rows (one record or a whole batch). All-or-nothing: the cap is checked for the entire batch first
    and the transaction is rolled back if any single row is refused."""
    if table not in SIM_TABLES: raise ValueError(f"{table} is not a simulated-data table")
    rows = list(rows)
    check_can_add(len(rows), path)
    cols = None
    try:
        with connect(path) as c:
            for r in rows:
                r = {**r, "created": db._now()}; r.pop("data_source", None)
                cols = list(r)
                c.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [r[k] for k in cols])
    except sqlite3.IntegrityError as e:
        if "SIMULATION_CAP_EXCEEDED" in str(e): raise SimulationCapExceeded("Rejected by the database cap guard.") from e
        raise
    for r in rows: audit(table, r[KEYS[table]], "INSERT", "SIMULATED", detail, path)


def guarded_update(table, key, fields, path=None):
    """Edit non-key fields of a simulated record. The record stays SIMULATED and the audit log keeps the change."""
    if table not in SIM_TABLES: raise ValueError(f"{table} is not a simulated-data table")
    fields = {k: v for k, v in fields.items() if k not in (KEYS[table], "data_source", "created")}
    with connect(path) as c:
        c.execute(f"UPDATE {table} SET {', '.join(f'{k}=?' for k in fields)} WHERE {KEYS[table]}=?", [*fields.values(), key])
    audit(table, key, "UPDATE", "SIMULATED", str(fields), path)


def guarded_delete(table, key, path=None):
    with connect(path) as c:
        c.execute(f"DELETE FROM {table} WHERE {KEYS[table]}=?", (key,))
    audit(table, key, "DELETE", "SIMULATED", "", path)


def origin_table(raw, path=None):
    """Counts by origin for the integrity monitor."""
    st = status(path)
    rows = [{"Origin": "REAL_DATASET", "Records": st["real"], "Counted in cap": "yes (denominator)", "Detail": ", ".join(f"{k}: {len(v)}" for k, v in raw.items())}]
    rows += [{"Origin": "SIMULATED", "Records": n, "Counted in cap": "yes", "Detail": t} for t, n in st["simulated_by_table"].items()]
    rows += [{"Origin": "USER_CREATED", "Records": st["user_created"], "Counted in cap": "no", "Detail": "user orders, stock transactions, reservations, manual purchase orders"},
             {"Origin": "DERIVED", "Records": st["derived"], "Counted in cap": "no", "Detail": "planned purchase orders and MRP results, with lineage"}]
    return pd.DataFrame(rows)
