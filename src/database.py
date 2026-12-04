"""SQLite persistence. Source workbooks are never written to; only user changes live here."""
import json, sqlite3
from datetime import datetime
import pandas as pd
from .config import ROOT

DB_PATH = ROOT / "database" / "aps_scp.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS integrity_meta (key TEXT PRIMARY KEY, value REAL);
CREATE TABLE IF NOT EXISTS sim_materials (material_id TEXT PRIMARY KEY, description TEXT NOT NULL, unit TEXT NOT NULL,
  opening_stock REAL NOT NULL CHECK (opening_stock >= 0), safety_stock REAL NOT NULL CHECK (safety_stock >= 0),
  reorder_level REAL NOT NULL, data_source TEXT NOT NULL DEFAULT 'SIMULATED' CHECK (data_source = 'SIMULATED'), created TEXT NOT NULL,
  CHECK (reorder_level >= safety_stock));
CREATE TABLE IF NOT EXISTS sim_bom (bom_id TEXT PRIMARY KEY, process_code TEXT NOT NULL, material_id TEXT NOT NULL,
  basis TEXT NOT NULL CHECK (basis IN ('PER_M2', 'PER_M2_PER_COLOUR')), rate_kg REAL NOT NULL CHECK (rate_kg > 0),
  data_source TEXT NOT NULL DEFAULT 'SIMULATED' CHECK (data_source = 'SIMULATED'), created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sim_supplier_offers (offer_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL, supplier_name TEXT NOT NULL, material_id TEXT NOT NULL,
  lead_time_days REAL NOT NULL CHECK (lead_time_days > 0), lot_size REAL NOT NULL CHECK (lot_size > 0), capacity_per_month REAL,
  data_source TEXT NOT NULL DEFAULT 'SIMULATED' CHECK (data_source = 'SIMULATED'), created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS data_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, table_name TEXT NOT NULL, record_key TEXT,
  action TEXT NOT NULL, data_source TEXT, detail TEXT, simulated_after INTEGER, pct_after REAL);
CREATE TABLE IF NOT EXISTS inventory_transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, material_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('RECEIPT', 'ADJUSTMENT', 'ISSUE')), qty_delta REAL NOT NULL, ref TEXT, note TEXT,
  data_source TEXT NOT NULL DEFAULT 'USER_CREATED');
CREATE TABLE IF NOT EXISTS reservations (order_id INTEGER NOT NULL, material_id TEXT NOT NULL, reserved_qty REAL NOT NULL DEFAULT 0,
  issued_qty REAL NOT NULL DEFAULT 0, updated TEXT, PRIMARY KEY (order_id, material_id));
CREATE TABLE IF NOT EXISTS purchase_orders (po_id INTEGER PRIMARY KEY AUTOINCREMENT, material_id TEXT NOT NULL, offer_id TEXT, supplier_id TEXT,
  qty REAL NOT NULL CHECK (qty > 0), order_date TEXT, expected_date TEXT,
  status TEXT NOT NULL CHECK (status IN ('Planned', 'Created', 'In Transit', 'Received', 'Cancelled')),
  origin TEXT NOT NULL, data_source TEXT NOT NULL, edited INTEGER NOT NULL DEFAULT 0, received_qty REAL, received_date TEXT, lineage TEXT, created TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activity_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, module TEXT, action TEXT NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS machine_downtime (id INTEGER PRIMARY KEY AUTOINCREMENT, machine_code TEXT NOT NULL, start TEXT NOT NULL, "end" TEXT NOT NULL, reason TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS machine_capacity (machine_code TEXT PRIMARY KEY, hours_per_day REAL NOT NULL, capacity_pct REAL NOT NULL);
CREATE TABLE IF NOT EXISTS machine_unavailable (machine_code TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS order_priority_override (order_id INTEGER PRIMARY KEY, priority_assigned INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS scenarios (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL, params TEXT NOT NULL, rule TEXT, objective TEXT, summary TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schedule_locks (order_id INTEGER NOT NULL, op_seq INTEGER NOT NULL, machine_code TEXT NOT NULL, start_ts TEXT NOT NULL, PRIMARY KEY (order_id, op_seq));
CREATE TABLE IF NOT EXISTS user_orders (order_id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, running_meter REAL NOT NULL, priority_assigned INTEGER NOT NULL, release_date TEXT NOT NULL, due_date TEXT NOT NULL, status TEXT, include_in_schedule INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS order_edits (order_id INTEGER PRIMARY KEY, running_meter REAL, release_date TEXT, due_date TEXT, status TEXT);
"""
RESET_TABLES = ["sim_materials", "sim_bom", "sim_supplier_offers", "data_audit", "inventory_transactions", "reservations", "purchase_orders", "app_settings", "activity_log", "machine_downtime", "machine_unavailable", "machine_capacity", "schedule_locks", "scenarios", "user_orders", "order_edits", "order_priority_override", "schedule_snapshot"]


SIM_TABLES = ["sim_materials", "sim_bom", "sim_supplier_offers"]
SIM_CAP_PCT = 15  # percent of (real + simulated) operational records


def _trigger_sql():
    total = " + ".join(f"(SELECT COUNT(*) FROM {t})" for t in SIM_TABLES)
    out = []
    for t in SIM_TABLES:
        out.append(f"""CREATE TRIGGER IF NOT EXISTS trg_cap_{t} BEFORE INSERT ON {t} BEGIN
  SELECT RAISE(ABORT, 'SIMULATION_CAP_EXCEEDED') WHERE
    100 * ({total} + 1) > {SIM_CAP_PCT} * (COALESCE((SELECT value FROM integrity_meta WHERE key = 'real_records'), 0) + {total} + 1);
END;""")
    return "\n".join(out)


def connect(path=None):
    p = path or DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(p)


def init_db(path=None):
    with connect(path) as c:
        c.executescript(SCHEMA)
        c.executescript(_trigger_sql())


def _now(): return datetime.now().isoformat(timespec="seconds")


# settings
def save_settings(d, path=None):
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO app_settings VALUES ('planning_settings', ?)", (json.dumps(d, default=str),))


def load_settings(path=None):
    with connect(path) as c:
        r = c.execute("SELECT value FROM app_settings WHERE key='planning_settings'").fetchone()
    return json.loads(r[0]) if r else {}


# activity
def log_activity(module, action, detail="", path=None):
    with connect(path) as c:
        c.execute("INSERT INTO activity_log (ts, module, action, detail) VALUES (?,?,?,?)", (_now(), module, action, detail))


def recent_activity(n=20, path=None):
    with connect(path) as c:
        return pd.read_sql_query("SELECT ts, module, action, detail FROM activity_log ORDER BY id DESC LIMIT ?", c, params=(n,))


# machine status
def add_downtime(machine_code, start, end, reason="", path=None):
    if pd.Timestamp(end) <= pd.Timestamp(start):
        raise ValueError("Downtime end must be after start.")
    with connect(path) as c:
        c.execute('INSERT INTO machine_downtime (machine_code, start, "end", reason, created) VALUES (?,?,?,?,?)',
                  (machine_code, pd.Timestamp(start).isoformat(), pd.Timestamp(end).isoformat(), reason, _now()))


def downtime_events(path=None):
    with connect(path) as c:
        df = pd.read_sql_query('SELECT id, machine_code, start, "end" AS end, reason FROM machine_downtime ORDER BY id', c)
    df["start"] = pd.to_datetime(df["start"]); df["end"] = pd.to_datetime(df["end"])
    return df


def delete_downtime(i, path=None):
    with connect(path) as c: c.execute("DELETE FROM machine_downtime WHERE id=?", (int(i),))


def set_machine_unavailable(machine_code, unavailable, path=None):
    with connect(path) as c:
        if unavailable: c.execute("INSERT OR IGNORE INTO machine_unavailable VALUES (?)", (machine_code,))
        else: c.execute("DELETE FROM machine_unavailable WHERE machine_code=?", (machine_code,))


def unavailable_machines(path=None):
    with connect(path) as c:
        return {r[0] for r in c.execute("SELECT machine_code FROM machine_unavailable")}


def set_capacity(machine_code, hours, pct, path=None):
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO machine_capacity VALUES (?,?,?)", (machine_code, float(hours), float(pct)))


def clear_capacity(machine_code, path=None):
    with connect(path) as c: c.execute("DELETE FROM machine_capacity WHERE machine_code=?", (machine_code,))


def capacities(path=None):
    with connect(path) as c:
        return {r[0]: {"hours": r[1], "pct": r[2]} for r in c.execute("SELECT machine_code, hours_per_day, capacity_pct FROM machine_capacity")}


# locks
def set_lock(order_id, op_seq, machine_code, start_ts, path=None):
    """Locks store the CALENDAR start time, so they stay valid if the planning calendar changes."""
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO schedule_locks VALUES (?,?,?,?)", (int(order_id), int(op_seq), machine_code, pd.Timestamp(start_ts).isoformat()))


def clear_lock(order_id, op_seq, path=None):
    with connect(path) as c: c.execute("DELETE FROM schedule_locks WHERE order_id=? AND op_seq=?", (int(order_id), int(op_seq)))


def locks(path=None):
    with connect(path) as c:
        return [dict(order_id=r[0], op_seq=r[1], machine_code=r[2], start_ts=r[3])
                for r in c.execute("SELECT order_id, op_seq, machine_code, start_ts FROM schedule_locks")]


# saved what-if scenarios (specifications and results only; they never change live data)
def save_scenario(name, kind, params, rule, objective, summary, path=None):
    with connect(path) as c:
        c.execute("INSERT INTO scenarios (name, kind, params, rule, objective, summary, created) VALUES (?,?,?,?,?,?,?)",
                  (name, kind, json.dumps(params, default=str), rule, objective, json.dumps(summary, default=str), _now()))


def scenarios(path=None):
    with connect(path) as c:
        return pd.read_sql_query("SELECT id, name, kind, params, rule, objective, summary, created FROM scenarios ORDER BY id DESC", c)


def delete_scenario(i, path=None):
    with connect(path) as c: c.execute("DELETE FROM scenarios WHERE id=?", (int(i),))


# user-created orders
def next_user_order_id(path=None):
    with connect(path) as c:
        r = c.execute("SELECT MAX(order_id) FROM user_orders").fetchone()[0]
    return max(r or 1000, 1000) + 1


def add_user_order(product_id, running_meter, priority, release, due, status="Pending", path=None):
    oid = next_user_order_id(path)
    with connect(path) as c:
        c.execute("INSERT INTO user_orders VALUES (?,?,?,?,?,?,?,0,?)", (oid, int(product_id), float(running_meter), int(priority),
                  pd.Timestamp(release).isoformat(), pd.Timestamp(due).isoformat(), status, _now()))
    return oid


def update_user_order(order_id, path=None, **f):
    cols = {"running_meter", "priority_assigned", "release_date", "due_date", "status", "include_in_schedule", "product_id"}
    f = {k: (pd.Timestamp(v).isoformat() if k.endswith("_date") else v) for k, v in f.items() if k in cols}
    with connect(path) as c:
        for k, v in f.items(): c.execute(f"UPDATE user_orders SET {k}=? WHERE order_id=?", (v, int(order_id)))


def delete_user_order(order_id, path=None):
    """Only user-created orders can be deleted; source records have no delete path."""
    with connect(path) as c:
        c.execute("DELETE FROM user_orders WHERE order_id=?", (int(order_id),))
        c.execute("DELETE FROM schedule_locks WHERE order_id=?", (int(order_id),))
        c.execute("DELETE FROM order_priority_override WHERE order_id=?", (int(order_id),))


def user_orders(path=None):
    with connect(path) as c:
        d = pd.read_sql_query("SELECT * FROM user_orders ORDER BY order_id", c)
    for col in ("release_date", "due_date"): d[col] = pd.to_datetime(d[col])
    d["include_in_schedule"] = d["include_in_schedule"].astype(bool)
    return d


# edits to original orders (original workbook values are kept alongside)
def set_order_edit(order_id, path=None, **f):
    cur = order_edits(path).get(int(order_id), {})
    cur.update({k: (pd.Timestamp(v).isoformat() if k.endswith("_date") and v is not None else v) for k, v in f.items()})
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO order_edits VALUES (?,?,?,?,?)", (int(order_id), cur.get("running_meter"), cur.get("release_date"), cur.get("due_date"), cur.get("status")))


def clear_order_edit(order_id, path=None):
    with connect(path) as c: c.execute("DELETE FROM order_edits WHERE order_id=?", (int(order_id),))


def order_edits(path=None):
    with connect(path) as c:
        return {r[0]: {"running_meter": r[1], "release_date": r[2], "due_date": r[3], "status": r[4]}
                for r in c.execute("SELECT order_id, running_meter, release_date, due_date, status FROM order_edits")}


# priority overrides (original Prioritas is never changed)
def set_priority_override(order_id, value, path=None):
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO order_priority_override VALUES (?,?)", (int(order_id), int(value)))


def clear_priority_override(order_id, path=None):
    with connect(path) as c: c.execute("DELETE FROM order_priority_override WHERE order_id=?", (int(order_id),))


def priority_overrides(path=None):
    with connect(path) as c:
        return {r[0]: r[1] for r in c.execute("SELECT order_id, priority_assigned FROM order_priority_override")}


# schedule snapshot
def save_schedule(df, path=None):
    with connect(path) as c:
        d = df.copy()
        for col in ("start_time", "end_time"): d[col] = d[col].astype(str)
        d.to_sql("schedule_snapshot", c, if_exists="replace", index=False)


def reset_demo(path=None):
    """Clears every user modification. Source workbooks are untouched."""
    with connect(path) as c:
        for t in RESET_TABLES: c.execute(f"DROP TABLE IF EXISTS {t}")
        c.execute("DELETE FROM integrity_meta WHERE key = 'seeded'") if _has(c, "integrity_meta") else None
    init_db(path)


def _has(c, table):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None


def get_setting(key, default=None, path=None):
    with connect(path) as c:
        r = c.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_setting(key, value, path=None):
    with connect(path) as c:
        c.execute("INSERT OR REPLACE INTO app_settings VALUES (?, ?)", (key, str(value)))


def read_table(name, path=None):
    with connect(path) as c:
        return pd.read_sql_query(f"SELECT * FROM {name}", c)
