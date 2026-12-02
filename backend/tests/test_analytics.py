"""SQL-Auswertungen gegen eine Testdatenbank mit bekannten Daten."""
from datetime import date, timedelta

import pytest

from conftest import YESTERDAY, add_order


@pytest.fixture
def five_customers(conn):
    """A..E mit Umsatz 50/30/10/5/5 und unterschiedlich lange zurückliegenden Bestellungen."""
    for i in range(5):
        add_order(conn, f"A{i}", "A", i, 10)          # 5 Aufträge, zuletzt gestern
    for i in range(4):
        add_order(conn, f"B{i}", "B", 10 + i, 7.5)    # 4 Aufträge, zuletzt vor 10 Tagen
    for i, amount in enumerate([3, 3, 4]):
        add_order(conn, f"C{i}", "C", 60 + i, amount)  # 3 Aufträge, zuletzt vor 60 Tagen
    for i in range(2):
        add_order(conn, f"D{i}", "D", 120 + i, 2.5)   # 2 Aufträge, zuletzt vor 120 Tagen
    add_order(conn, "E0", "E", 300, 5)                # 1 Auftrag vor 300 Tagen


def test_abc_klassen(client, five_customers):
    d = client.get("/api/analytics/abc?dimension=customer&months=12").json()
    classes = {r["key"]: r["class"] for r in d["items"]}
    # kumuliert vor dem Kunden: A 0 %, B 50 %, C 80 %, D 90 %, E 95 %
    assert classes == {"A": "A", "B": "A", "C": "B", "D": "B", "E": "C"}
    assert d["items"][-1]["cum_share"] == 100
    assert d["summary"]["A"]["count"] == 2


def test_abc_produkte_mit_marge(client, conn):
    add_order(conn, "1", "A", 0, 100, cost=60, material="P1")
    add_order(conn, "2", "A", 1, 50, cost=40, material="P2")
    items = client.get("/api/analytics/abc?dimension=product&months=12").json()["items"]
    assert [(i["key"], i["margin_pct"]) for i in items] == [("P1", 40.0), ("P2", 20.0)]


def test_rfm_segmente(client, five_customers):
    d = client.get("/api/analytics/rfm?months=12").json()
    by = {c["customer"]: c for c in d["customers"]}
    assert (by["A"]["r"], by["A"]["f"], by["A"]["m"]) == (5, 5, 5)
    assert by["A"]["segment"] == "Top-Kunden"
    assert by["B"]["recency_days"] == 10 and by["B"]["segment"] == "Top-Kunden"
    assert by["C"]["segment"] == "Nachlassend"     # letzte Bestellung vor 60 Tagen
    assert by["D"]["segment"] == "Verloren"
    assert by["E"]["segment"] == "Verloren"
    assert sum(s["customers"] for s in d["segments"]) == 5


def test_trend_vorjahr_und_gleitender_durchschnitt(client, conn):
    this_month = YESTERDAY.replace(day=1)
    last = (this_month - timedelta(days=1)).replace(day=1)            # Vormonat
    year_before = last.replace(year=last.year - 1)
    add_order(conn, "1", "A", year_before, 100)
    add_order(conn, "2", "A", last, 150)
    months = {m["month"]: m for m in client.get("/api/analytics/trend").json()["months"]}

    assert months[last.isoformat()]["yoy_pct"] == 50.0
    assert months[last.isoformat()]["revenue_prev_year"] == 100
    # Lücken werden mit 0 aufgefüllt: Ø der letzten 3 Monate = (0 + 0 + 150) / 3
    assert months[last.isoformat()]["moving_avg_3m"] == 50.0
    assert months[last.isoformat()]["margin_pct"] == 40.0


def test_trend_laufender_monat_ohne_vergleich(client, conn):
    add_order(conn, "1", "A", 0, 100)
    add_order(conn, "2", "A", 400, 100)
    current = client.get("/api/analytics/trend").json()["months"][-1]
    if (YESTERDAY + timedelta(days=1)).month != YESTERDAY.month:
        pytest.skip("Gestern war Monatsende – der Monat ist vollständig")
    assert current["partial"] is True
    assert current["yoy_pct"] is None and current["moving_avg_3m"] is None


def test_kohorten(client, conn):
    first = date(2025, 1, 15)
    add_order(conn, "1", "ALT", first, 10)                       # erster Datenmonat -> Bestandskunde
    add_order(conn, "2", "NEU", date(2025, 2, 3), 10)            # Kohorte Feb 2025
    add_order(conn, "3", "NEU", date(2025, 4, 20), 10)           # aktiv im Monat +2
    cohorts = client.get("/api/analytics/cohorts").json()["cohorts"]
    assert len(cohorts) == 1
    assert cohorts[0]["cohort"] == "2025-02-01" and cohorts[0]["size"] == 1
    assert [r["offset"] for r in cohorts[0]["retention"]] == [0, 2]


def test_ohne_daten_kommt_404(client):
    assert client.get("/api/analytics/abc").status_code == 404
