"""Initialises the SQLite database (schema, cap triggers) and seeds the capped demonstration data.
Run:  python database/init_db.py        (the app also does this automatically on first start)"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from src import database as db, data_registry as reg
from src.data_loader import load_raw
from src.simulated_data import seed_demo

if __name__ == "__main__":
    db.init_db(); raw = load_raw(); seed_demo(raw)
    s = reg.status()
    print(f"Database ready at {db.DB_PATH}: {s['real']} real, {s['simulated']} simulated records ({s['simulated_pct']:.1f}%, cap {s['cap_pct']}%).")
