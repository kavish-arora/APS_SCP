import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import pytest


@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    """An isolated, seeded database so material tests never touch the app's real one."""
    from src import database as db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db.init_db()
    from src.data_loader import load_raw
    from src.simulated_data import seed_demo
    seed_demo(load_raw())
    return db
