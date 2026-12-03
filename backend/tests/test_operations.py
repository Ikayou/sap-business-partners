"""Bedarfsplanung, Anzahlungsrechnungen und Montageunterlagen."""
from conftest import add_order

TOKEN = {"X-Automation-Token": "test-token"}


def master_data(conn):
    """Fahrrad BIKE: Stückliste je 100 Stück -> 100 Rahmen, 200 Räder; Handelsware TOY ohne Stückliste."""
    conn.execute("INSERT INTO sap.bom (material, plant, base_quantity, unit) VALUES ('BIKE', '1710', 100, 'PC')")
    conn.execute("""INSERT INTO sap.bom_item (material, plant, item, component, description, quantity, unit) VALUES
                    ('BIKE', '1710', '0010', 'FRAME', 'Rahmen', 100, 'PC'),
                    ('BIKE', '1710', '0020', 'WHEEL', 'Rad', 200, 'PC')""")
    conn.execute("""INSERT INTO sap.stock (material, plant, quantity, unit) VALUES
                    ('BIKE', '1710', 3, 'PC'), ('FRAME', '1710', 1, 'PC'), ('WHEEL', '1710', 100, 'PC'),
                    ('TOY', '1710', 50, 'PC')""")
    conn.execute("""INSERT INTO sap.purchase_order_item (purchase_order, item, material, plant, open_quantity, unit)
                    VALUES ('4500000001', '10', 'FRAME', '1710', 2, 'PC')""")


def set_quantity(conn, order_id, qty):
    conn.execute("UPDATE sap.sales_order_item SET quantity = %s WHERE sales_order = %s", (qty, order_id))


def test_bedarfsplanung_zwei_stufen(client, conn):
    master_data(conn)
    add_order(conn, "1", "A", 1, 1000, status="A", material="BIKE")
    set_quantity(conn, "1", 10)
    add_order(conn, "2", "A", 1, 100, status="A", material="TOY")
    add_order(conn, "3", "A", 1, 100, status="C", material="BIKE")   # abgeschlossen -> kein Bedarf
    d = client.get("/api/purchasing/mrp?days=30").json()

    bike = next(r for r in d["production"] if r["material"] == "BIKE")
    assert (bike["gross"], bike["stock"], bike["net"], bike["status"]) == (10, 3, 7, "Fehlmenge")
    comps = {r["material"]: r for r in d["purchasing"] if r["level"] == 2}
    # 7 Fahrräder netto -> 7 Rahmen (Bestand 1 + Bestellung 2) und 14 Räder (Bestand 100)
    assert (comps["FRAME"]["gross"], comps["FRAME"]["net"], comps["FRAME"]["status"]) == (7, 4, "Fehlmenge")
    assert comps["WHEEL"]["net"] == 0 and comps["WHEEL"]["status"] != "Fehlmenge"
    toy = next(r for r in d["purchasing"] if r["material"] == "TOY")
    assert toy["level"] == 1 and toy["net"] == 0
    assert d["summary"]["Fehlmenge"] == 2
    assert "WITH demand" in d["sql"]


def test_anzahlungsrechnungen_nur_mit_token(client, conn):
    assert client.post("/api/down-payments/run").status_code == 401
    assert client.post("/api/down-payments/run", headers={"X-Automation-Token": "falsch"}).status_code == 401


def test_anzahlungsrechnungen_idempotent(client, conn):
    add_order(conn, "1", "A", 0, 300_000, status="A")
    add_order(conn, "2", "B", 1, 50_000, status="A")      # zu klein
    add_order(conn, "3", "C", 1, 400_000, status="C")     # abgeschlossen
    add_order(conn, "4", "D", 10, 500_000, status="A")    # zu alt
    r = client.post("/api/down-payments/run?min_amount=200000&rate=30&days=3", headers=TOKEN).json()
    assert r["created"] == 1
    inv = r["items"][0]
    assert inv["salesOrder"] == "1" and inv["amount"] == 90_000 and inv["invoiceNo"].startswith("AZ-")

    again = client.post("/api/down-payments/run?min_amount=200000&days=3", headers=TOKEN).json()
    assert again["created"] == 0                        # keine zweite Rechnung für denselben Auftrag

    pdf = client.get(inv["pdfPath"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    sent = client.post(f"/api/down-payments/{inv['invoiceNo']}/sent", json={"to": "buchhaltung@example.com"},
                       headers=TOKEN)
    assert sent.status_code == 200
    listed = client.get("/api/down-payments").json()["items"]
    assert listed[0]["sentTo"] == "buchhaltung@example.com" and listed[0]["sentAt"]


def test_unbekannte_rechnung(client, conn):
    assert client.get("/api/down-payments/AZ-2026-99999.pdf").status_code == 404
    assert client.get("/api/down-payments/x;drop.pdf").status_code == 400


def test_montageunterlagen_pdf():
    import pdfdocs
    from datetime import date
    pdf = pdfdocs.assembly_documents(
        {"id": "1", "customer": "A", "customerName": "Kunde A – Test", "date": date(2026, 1, 2),
         "requestedDate": None, "plant": "1710"}, None,
        [{"item": "10", "material": "BIKE", "text": "Fahrrad", "quantity": 2, "unit": "PC",
          "components": [{"component": "FRAME", "description": "Rahmen", "required": 2.0, "stock": 1.0, "unit": "PC"}]},
         {"item": "20", "material": "TOY", "text": "Spielzeug", "quantity": 1, "unit": "PC", "components": []}])
    assert pdf.startswith(b"%PDF")
