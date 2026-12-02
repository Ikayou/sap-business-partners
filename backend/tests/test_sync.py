"""Speichern der SAP-Daten und Tages-Snapshot (ohne SAP-Aufrufe)."""
from datetime import datetime, timezone

from conftest import YESTERDAY, add_order
from sync import save, snapshot

NOW = datetime.now(timezone.utc)


def order(order_id, amount, status="B"):
    return (order_id, "C1", YESTERDAY.isoformat(), NOW, amount, "USD", status, "", "1710", "01")


def item(order_id, pos, amount):
    return (order_id, pos, "BIKE", "Bike", "L001", 1, "PC", amount, amount * 0.5, "USD")


def test_save_aktualisiert_auftrag_und_ersetzt_positionen(conn):
    save(conn, [order("1", 300)], [item("1", "10", 100), item("1", "20", 200)])
    # SAP meldet eine Änderung: neuer Betrag, Position 20 gelöscht
    save(conn, [order("1", 150, status="C")], [item("1", "10", 150)])

    o = conn.execute("SELECT net_amount, sd_status FROM sap.sales_order WHERE sales_order = '1'").fetchone()
    items = conn.execute("SELECT item, net_amount FROM sap.sales_order_item ORDER BY item").fetchall()
    assert (float(o["net_amount"]), o["sd_status"]) == (150, "C")
    assert [(i["item"], float(i["net_amount"])) for i in items] == [("10", 150)]


def test_save_ignoriert_positionen_ohne_auftrag(conn):
    save(conn, [order("1", 100)], [item("1", "10", 100), item("999", "10", 50)])
    assert conn.execute("SELECT count(*) AS n FROM sap.sales_order_item").fetchone()["n"] == 1


def test_snapshot_berechnet_auftragsbestand(conn):
    add_order(conn, "1", "A", 0, 100, status="A")              # offen
    add_order(conn, "2", "A", 10, 200, status="B", blocked="01")  # in Bearbeitung, gesperrt
    add_order(conn, "3", "B", 5, 400, status="C")              # abgeschlossen -> nicht im Bestand
    add_order(conn, "4", "B", 120, 800, status="B")            # älter als 90 Tage -> nicht im Bestand
    snapshot(conn)

    s = conn.execute("SELECT * FROM sap.daily_snapshot").fetchone()
    assert s["snapshot_date"] == YESTERDAY
    assert (float(s["backlog_total"]), s["backlog_count"], s["backlog_blocked"]) == (300, 2, 1)
    assert (s["orders_30d"], float(s["total_30d"]), s["active_customers_30d"]) == (3, 700, 2)
