"""Verbindung zur PostgreSQL-Datenbank mit den synchronisierten SAP-Daten."""
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

load_dotenv()
DATABASE_URL = os.environ.get("DATABASE_URL", "")
SCHEMA_FILE = Path(__file__).resolve().parent.parent / "db" / "schema.sql"

_pool: ConnectionPool | None = None


def connect() -> psycopg.Connection:
    """Einzelne Verbindung (für den Sync)."""
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def pool() -> ConnectionPool:
    """Verbindungspool für die API (wird beim ersten Zugriff geöffnet)."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=4,
                               kwargs={"row_factory": dict_row}, open=True)
    return _pool


def query(sql: str, params: dict | None = None) -> list[dict]:
    with pool().connection() as conn:
        return conn.execute(sql, params or {}).fetchall()


def ensure_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA_FILE.read_text())
