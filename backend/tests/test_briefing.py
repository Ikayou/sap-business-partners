"""Tagesbericht (/api/briefing) aus PostgreSQL."""
from datetime import timedelta

from conftest import YESTERDAY, add_order


def ok_sync(conn):
    conn.execute("INSERT INTO sap.sync_run (mode, finished_at, status) VALUES ('delta', now(), 'ok')")


def rfm(conn, day, customer, segment):
    conn.execute("INSERT INTO sap.rfm_snapshot (snapshot_date, currency, customer_id, segment, r, f, m, monetary) "
                 "VALUES (%s, 'USD', %s, %s, 3, 3, 3, 100)", (day, customer, segment))


def test_kennzahlen_und_vergleiche(client, conn):
    ok_sync(conn)
    add_order(conn, "1", "A", 0, 250_000, status="B")      # gestern, Großauftrag, im Bestand
    add_order(conn, "2", "B", 5, 50_000, status="A", blocked="01")
    add_order(conn, "3", "A", 35, 100_000)                 # Vorperiode
    add_order(conn, "4", "OLD", 40, 70_000)                # nur in der Vorperiode -> inaktiv
    add_order(conn, "5", "B", 500, 10_000)                 # B hat vor über einem Jahr bestellt
    d = client.get("/api/briefing?large_from=100000").json()

    assert d["refDate"] == YESTERDAY.isoformat()
    assert d["kpi"]["current"]["total"] == 300_000 and d["kpi"]["current"]["count"] == 2
    assert d["kpi"]["current"]["blocked"] == 1
    assert d["kpi"]["previous"]["total"] == 170_000
    assert d["backlog"] == {**d["backlog"], "total": 300_000, "count": 2, "open": 1, "inProcess": 1, "blocked": 1}
    assert [o["id"] for o in d["largeOrders"]["items"]] == ["1"]
    assert d["concentration"]["top3Share"] == 100.0
    assert d["concentration"]["top3"][0]["customer"] == "A"
    # A und B haben im Jahr vor den 30 Tagen bestellt (B nur vor über einem Jahr -> zählt als neu)
    assert [c["customer"] for c in d["newCustomers"]["items"]] == ["B"]
    assert [c["customer"] for c in d["inactiveCustomers"]["items"]] == ["OLD"]
    assert d["warnings"] == ["Keine RFM-Momentaufnahme für den Stichtag (Segmentwechsel fehlen)"]


def test_monat_bis_stichtag(client, conn):
    ok_sync(conn)
    add_order(conn, "1", "A", YESTERDAY.replace(day=1), 100)
    prev_month_start = (YESTERDAY.replace(day=1) - timedelta(days=1)).replace(day=1)
    add_order(conn, "2", "A", prev_month_start, 80)
    m = client.get("/api/briefing").json()["monthToDate"]
    assert m["current"]["total"] == 100 and m["previous"]["total"] == 80
    assert m["changePct"] == 25.0


def test_segmentwechsel(client, conn):
    ok_sync(conn)
    add_order(conn, "1", "A", 0, 100)
    week_ago = YESTERDAY - timedelta(days=7)
    rfm(conn, week_ago, "A", "Top-Kunden")
    rfm(conn, week_ago, "B", "Gefährdet")
    rfm(conn, YESTERDAY, "A", "Gefährdet")     # schlechter
    rfm(conn, YESTERDAY, "B", "Treue Kunden")  # besser
    r = client.get("/api/briefing").json()["rfmChanges"]
    assert r["compareDate"] == week_ago.isoformat()
    assert (r["downgrades"], r["upgrades"]) == (1, 1)
    assert r["items"][0]["customer"] == "A" and r["items"][0]["now"] == "Gefährdet"


def test_warnung_bei_fehlgeschlagenem_sync(client, conn):
    add_order(conn, "1", "A", 3, 100)          # Daten nur bis vor 3 Tagen
    conn.execute("INSERT INTO sap.sync_run (mode, finished_at, status, message) "
                 "VALUES ('delta', now(), 'error', 'Kontingent erschöpft')")
    warnings = client.get("/api/briefing").json()["warnings"]
    assert any("fehlgeschlagen: Kontingent erschöpft" in w for w in warnings)
    assert any("Kein erfolgreicher Sync" in w for w in warnings)
    assert any("Daten nur bis" in w for w in warnings)
