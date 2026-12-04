"""Activity log (stored in SQLite): who did what in which module."""
from . import database as db


def log(module, action, detail="", path=None):
    db.log_activity(module, action, detail, path)


def recent(n=20, path=None):
    return db.recent_activity(n, path)
