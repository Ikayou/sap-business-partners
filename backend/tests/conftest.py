"""Test-Setup: eigene Datenbank sap_test (wird bei jedem Testlauf neu aufgebaut).

Lokal wird die Adresse aus backend/.env abgeleitet (gleicher Server, Datenbank sap_test).
In CI wird TEST_DATABASE_URL gesetzt (GitHub-Actions-Service-Container).
"""
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import psycopg
import pytest
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


def _test_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        return url
    base = dotenv_values(BACKEND / ".env").get("DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not base:
        pytest.exit("TEST_DATABASE_URL oder DATABASE_URL (backend/.env) fehlt", returncode=2)
    return base.rsplit("/", 1)[0] + "/sap_test"


TEST_URL = _test_url()
assert TEST_URL.rsplit("/", 1)[1].endswith("_test"), "Tests laufen nur gegen eine *_test-Datenbank"

# Vor dem Import von db/analytics/main setzen (load_dotenv überschreibt vorhandene Werte nicht)
os.environ["DATABASE_URL"] = TEST_URL
os.environ.setdefault("SAP_API_KEY", "test")
os.environ["AUTOMATION_TOKEN"] = "test-token"


def _create_database() -> None:
    admin = TEST_URL.rsplit("/", 1)[0] + "/postgres"
    name = TEST_URL.rsplit("/", 1)[1]
    with psycopg.connect(admin, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(f'CREATE DATABASE "{name}"')


@pytest.fixture(scope="session")
def database():
    _create_database()
    from db import SCHEMA_FILE
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS sap CASCADE")
        conn.execute(SCHEMA_FILE.read_text())
    yield TEST_URL


@pytest.fixture
def conn(database):
    """Leere Tabellen für jeden Test."""
    from psycopg.rows import dict_row
    with psycopg.connect(database, autocommit=True, row_factory=dict_row) as c:
        c.execute("TRUNCATE sap.sales_order, sap.sales_order_item, sap.customer, sap.sync_run, "
                  "sap.daily_snapshot, sap.rfm_snapshot, sap.initial_load, sap.bom, sap.bom_item, sap.stock, "
                  "sap.purchase_order_item, sap.down_payment_invoice CASCADE")
        yield c


@pytest.fixture
def client(conn):
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


YESTERDAY = date.today() - timedelta(days=1)


def add_order(conn, order_id: str, customer: str, days_ago: int | date, amount: float, *,
              status: str = "C", currency: str = "USD", blocked: str = "", cost: float | None = None,
              material: str = "BIKE") -> None:
    """Auftrag mit einer Position anlegen. days_ago: Tage vor gestern (0 = gestern) oder ein Datum."""
    day = days_ago if isinstance(days_ago, date) else YESTERDAY - timedelta(days=days_ago)
    conn.execute("INSERT INTO sap.customer (customer_id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                 (customer, f"Kunde {customer}"))
    conn.execute("""INSERT INTO sap.sales_order (sales_order, sold_to_party, creation_date, last_change, net_amount,
                                                 currency, sd_status, delivery_block)
                    VALUES (%s, %s, %s, now(), %s, %s, %s, %s)""",
                 (order_id, customer, day, amount, currency, status, blocked))
    conn.execute("""INSERT INTO sap.sales_order_item (sales_order, item, material, item_text, net_amount, cost_amount,
                                                      currency, quantity, unit)
                    VALUES (%s, '10', %s, %s, %s, %s, %s, 1, 'PC')""",
                 (order_id, material, f"Produkt {material}", amount, amount * 0.6 if cost is None else cost, currency))
