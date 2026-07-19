"""
Database connection manager using SQLite.
Design decision: SQLite for portability/demo; swap conn string for PostgreSQL in prod.
"""

import sqlite3
import threading
from .schema import SCHEMA_SQL

_local = threading.local()
DB_PATH = "payout_system.db"


def get_connection(db_path: str = DB_PATH) -> sqlite3.Connection:
    """Return a thread-local SQLite connection with row_factory set."""
    if not hasattr(_local, "conn") or _local.conn is None:
        _local.conn = sqlite3.connect(db_path, check_same_thread=False)
        _local.conn.row_factory = sqlite3.Row
        _local.conn.execute("PRAGMA journal_mode=WAL;")   # better concurrency
        _local.conn.execute("PRAGMA foreign_keys=ON;")
    return _local.conn


def init_db(db_path: str = DB_PATH):
    """Create all tables and indexes."""
    conn = get_connection(db_path)
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def close_connection():
    if hasattr(_local, "conn") and _local.conn:
        _local.conn.close()
        _local.conn = None
