"""Connection and transaction policy shared by SQLite adapters."""
from contextlib import contextmanager
import sqlite3


@contextmanager
def connection(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()
