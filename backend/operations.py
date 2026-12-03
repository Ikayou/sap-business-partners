"""Prozesse: Materialbedarfsplanung (Einkauf), Anzahlungsrechnungen, Montageunterlagen."""
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone

import requests
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

import pdfdocs
from analytics import _clean, _run
from db import pool
from sap_client import get

router = APIRouter(prefix="/api")

PLANT = "1710"


def require_token(x_automation_token: str | None = Header(None)):
    """Schreibende Aufrufe (n8n) nur mit Token aus backend/.env (AUTOMATION_TOKEN)."""
    expected = os.environ.get("AUTOMATION_TOKEN", "")
    if not expected:
        raise HTTPException(503, "AUTOMATION_TOKEN ist im Backend nicht gesetzt")
    if not x_automation_token or not secrets.compare_digest(x_automation_token, expected):
        raise HTTPException(401, "Ungültiger oder fehlender Header X-Automation-Token")


def _valid(value: str, pattern: str = r"^[A-Za-z0-9_-]{1,20}$") -> str:
    if not re.match(pattern, value):
        raise HTTPException(400, "Ungültige Nummer")
    return value


def _address(customer: str) -> dict | None:
    """Erste Adresse des Geschäftspartners aus SAP (für Rechnung und Montageunterlagen)."""
    try:
        rows = get("API_BUSINESS_PARTNER", f"A_BusinessPartner('{customer}')/to_BusinessPartnerAddress", {
            "$top": 1, "$select": "StreetName,HouseNumber,PostalCode,CityName,Country"})
    except requests.RequestException:
        return None  # Dokument trotzdem erzeugen, nur ohne Adresse
    if not rows:
        return None
    a = rows[0]
    return {"street": f"{a['StreetName']} {a['HouseNumber']}".strip(), "postalCode": a["PostalCode"],
            "city": a["CityName"], "country": a["Country"]}


# --- Materialbedarfsplanung (Einkauf) -------------------------------------------------

MRP_SQL = """
        WITH demand AS (               -- Bedarf: offene Kundenauftragspositionen im Planungshorizont
            SELECT i.material, max(i.item_text) AS text, sum(i.quantity) AS qty, max(i.unit) AS unit
            FROM sap.sales_order_item i JOIN sap.sales_order o USING (sales_order)
            WHERE o.sd_status IN ('A', 'B') AND i.material <> ''
              AND o.creation_date BETWEEN %(to)s::date - %(days)s + 1 AND %(to)s
            GROUP BY i.material
        ),
        usage AS (                     -- Verbrauch: verkaufte Menge der letzten 90 Tage (für die Reichweite)
            SELECT i.material, sum(i.quantity) / 90.0 AS per_day
            FROM sap.sales_order_item i JOIN sap.sales_order o USING (sales_order)
            WHERE o.creation_date BETWEEN %(to)s::date - 89 AND %(to)s AND i.material <> ''
            GROUP BY i.material
        ),
        stock AS (SELECT material, quantity FROM sap.stock WHERE plant = %(plant)s),
        po AS (SELECT material, sum(open_quantity) AS qty FROM sap.purchase_order_item
               WHERE plant = %(plant)s GROUP BY material),
        bom AS (                       -- Stückliste: Menge je 1 Stück Fertigerzeugnis
            SELECT b.material, bi.component, max(bi.description) AS description,
                   sum(bi.quantity / b.base_quantity) AS per_unit, max(bi.unit) AS unit
            FROM sap.bom b JOIN sap.bom_item bi USING (material, plant)
            WHERE b.plant = %(plant)s
            GROUP BY b.material, bi.component
        ),
        level1 AS (                    -- Stufe 1: Fertigerzeugnisse und Handelswaren netto
            SELECT d.material, d.text, d.unit, d.qty AS gross, coalesce(s.quantity, 0) AS stock,
                   coalesce(p.qty, 0) AS open_po,
                   greatest(d.qty - coalesce(s.quantity, 0) - coalesce(p.qty, 0), 0) AS net,
                   EXISTS (SELECT 1 FROM bom WHERE bom.material = d.material) AS has_bom,
                   coalesce(u.per_day, 0) AS per_day
            FROM demand d
            LEFT JOIN stock s USING (material) LEFT JOIN po p USING (material) LEFT JOIN usage u USING (material)
        ),
        level2 AS (                    -- Stufe 2: Stücklistenauflösung des Nettobedarfs
            SELECT bom.component AS material, max(bom.description) AS text, max(bom.unit) AS unit,
                   sum(l.net * bom.per_unit) AS gross,
                   sum(coalesce(u.per_day, 0) * bom.per_unit) AS per_day
            FROM bom
            JOIN level1 l ON l.material = bom.material
            LEFT JOIN usage u ON u.material = bom.material
            GROUP BY bom.component
        ),
        result AS (
            SELECT 1 AS level, material, text, unit, CASE WHEN has_bom THEN 'Fertigung' ELSE 'Einkauf' END AS procurement,
                   gross, stock, open_po, net, per_day
            FROM level1
            UNION ALL
            SELECT 2, l.material, l.text, l.unit, 'Einkauf', l.gross, coalesce(s.quantity, 0), coalesce(p.qty, 0),
                   greatest(l.gross - coalesce(s.quantity, 0) - coalesce(p.qty, 0), 0), l.per_day
            FROM level2 l LEFT JOIN stock s USING (material) LEFT JOIN po p USING (material)
        )
        SELECT level, material, text, unit, procurement,
               round(gross, 0) AS gross, round(stock, 0) AS stock, round(open_po, 0) AS open_po,
               ceil(net) AS net,                                   -- Vorschlag: aufrunden auf ganze Stück
               round((stock + open_po) / nullif(per_day, 0))       AS coverage_days,
               CASE WHEN net > 0                                   THEN 'Fehlmenge'
                    WHEN per_day > 0 AND (stock + open_po) / per_day < %(tight_days)s THEN 'Knapp'
                    WHEN per_day > 0 AND (stock + open_po) / per_day > %(excess_days)s THEN 'Überbestand'
                    ELSE 'OK' END                                  AS status
        FROM result
        ORDER BY (net > 0) DESC, level, net DESC, material"""


@router.get("/purchasing/mrp")
def mrp(days: int = Query(90, ge=7, le=365), tight_days: int = Query(30, ge=1), excess_days: int = Query(365, ge=30)):
    """Bedarfsplanung für Werk 1710: Brutto -> Bestand -> offene Bestellungen -> Netto, zwei Stufen."""
    to = date.today() - timedelta(days=1)
    rows = _run(MRP_SQL, {"to": to, "days": days, "plant": PLANT, "tight_days": tight_days,
                          "excess_days": excess_days})
    meta = _run("""SELECT (SELECT count(*) FROM sap.bom) AS boms, (SELECT count(*) FROM sap.stock) AS stock,
                          (SELECT count(*) FROM sap.purchase_order_item) AS purchase_items""", {})[0]
    summary = {s: sum(1 for r in rows if r["status"] == s) for s in ("Fehlmenge", "Knapp", "OK", "Überbestand")}
    return {"plant": PLANT, "to": to, "days": days, "tightDays": tight_days, "excessDays": excess_days,
            "master": meta, "summary": summary,
            "production": [r for r in rows if r["procurement"] == "Fertigung"],
            "purchasing": [r for r in rows if r["procurement"] == "Einkauf"],
            "sql": _clean(MRP_SQL)}


# --- Anzahlungsrechnungen ------------------------------------------------------------

CANDIDATES_SQL = """
        SELECT o.sales_order, o.sold_to_party AS customer_id, coalesce(c.name, o.sold_to_party) AS customer_name,
               o.creation_date AS order_date, o.net_amount AS order_amount, o.currency
        FROM sap.sales_order o
        LEFT JOIN sap.customer c ON c.customer_id = o.sold_to_party
        WHERE o.creation_date BETWEEN %(from)s AND %(to)s
          AND o.net_amount >= %(min_amount)s
          AND o.sd_status IN ('A', 'B')                          -- noch nicht abgeschlossen
          AND NOT EXISTS (SELECT 1 FROM sap.down_payment_invoice d WHERE d.sales_order = o.sales_order)
        ORDER BY o.creation_date, o.sales_order"""


def _invoice_row(inv: dict) -> dict:
    return {"invoiceNo": inv["invoice_no"], "salesOrder": inv["sales_order"], "customerId": inv["customer_id"],
            "customerName": inv["customer_name"], "orderDate": inv["order_date"],
            "orderAmount": float(inv["order_amount"]), "ratePct": float(inv["rate_pct"]),
            "amount": float(inv["amount"]), "currency": inv["currency"].strip(), "dueDate": inv["due_date"],
            "createdAt": inv["created_at"], "sentAt": inv["sent_at"], "sentTo": inv["sent_to"],
            "pdfPath": f"/api/down-payments/{inv['invoice_no']}.pdf"}


@router.get("/down-payments")
def down_payments(limit: int = Query(50, ge=1, le=500)):
    rows = _run("SELECT * FROM sap.down_payment_invoice ORDER BY created_at DESC, invoice_no DESC LIMIT %(limit)s",
                {"limit": limit})
    return {"items": [_invoice_row(r) for r in rows]}


@router.get("/down-payments/candidates")
def down_payment_candidates(min_amount: float = Query(200000, ge=0), days: int = Query(3, ge=1, le=31)):
    to = date.today() - timedelta(days=1)
    rows = _run(CANDIDATES_SQL, {"from": to - timedelta(days=days - 1), "to": to, "min_amount": min_amount})
    return {"minAmount": min_amount, "from": to - timedelta(days=days - 1), "to": to, "items": rows,
            "sql": _clean(CANDIDATES_SQL)}


@router.post("/down-payments/run", dependencies=[Depends(require_token)])
def run_down_payments(min_amount: float = Query(200000, ge=0), rate: float = Query(30, gt=0, le=100),
                      days: int = Query(3, ge=1, le=31), limit: int = Query(5, ge=1, le=50),
                      payment_days: int = Query(14, ge=1, le=90)):
    """Für neue Großaufträge (ab min_amount, letzte `days` Tage) je eine Anzahlungsrechnung anlegen.

    Idempotent: ein Auftrag bekommt nie zwei Anzahlungsrechnungen (UNIQUE auf sales_order).
    """
    to = date.today() - timedelta(days=1)
    created = []
    with pool().connection() as conn:
        candidates = conn.execute(CANDIDATES_SQL, {"from": to - timedelta(days=days - 1), "to": to,
                                                   "min_amount": min_amount}).fetchall()
        for c in candidates[:limit]:
            amount = round(float(c["order_amount"]) * rate / 100, 2)
            row = conn.execute("""
                INSERT INTO sap.down_payment_invoice (invoice_no, sales_order, customer_id, customer_name, order_date,
                                                      order_amount, rate_pct, amount, currency, due_date)
                VALUES ('AZ-' || extract(year FROM current_date)::int || '-'
                              || lpad(nextval('sap.down_payment_invoice_seq')::text, 5, '0'),
                        %s, %s, %s, %s, %s, %s, %s, %s, current_date + %s)
                ON CONFLICT (sales_order) DO NOTHING
                RETURNING *""", (c["sales_order"], c["customer_id"], c["customer_name"], c["order_date"],
                                 c["order_amount"], rate, amount, c["currency"], payment_days)).fetchone()
            if row:
                created.append(_invoice_row(row))
        conn.commit()
    return {"created": len(created), "remaining": max(len(candidates) - limit, 0), "items": created}


def _invoice(invoice_no: str) -> dict:
    _valid(invoice_no, r"^AZ-\d{4}-\d{5}$")
    rows = _run("SELECT * FROM sap.down_payment_invoice WHERE invoice_no = %(no)s", {"no": invoice_no})
    if not rows:
        raise HTTPException(404, "Anzahlungsrechnung nicht gefunden")
    return rows[0]


@router.get("/down-payments/{invoice_no}.pdf")
def down_payment_pdf(invoice_no: str):
    inv = _invoice(invoice_no)
    pdf = pdfdocs.down_payment_invoice({**inv, "currency": inv["currency"].strip()}, _address(inv["customer_id"]))
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{invoice_no}.pdf"'})


class SentInfo(BaseModel):
    to: str


@router.post("/down-payments/{invoice_no}/sent", dependencies=[Depends(require_token)])
def mark_sent(invoice_no: str, info: SentInfo):
    _invoice(invoice_no)
    with pool().connection() as conn:
        conn.execute("UPDATE sap.down_payment_invoice SET sent_at = now(), sent_to = %s WHERE invoice_no = %s",
                     (info.to[:200], invoice_no))
        conn.commit()
    return {"invoiceNo": invoice_no, "sentAt": datetime.now(timezone.utc), "sentTo": info.to}


# --- Montageunterlagen ----------------------------------------------------------------

COMPONENTS_SQL = """
        SELECT bi.component, bi.description, bi.unit,
               %(qty)s * bi.quantity / b.base_quantity AS required,
               coalesce(s.quantity, 0)                  AS stock
        FROM sap.bom b
        JOIN sap.bom_item bi USING (material, plant)
        LEFT JOIN sap.stock s ON s.material = bi.component AND s.plant = b.plant
        WHERE b.material = %(material)s AND b.plant = %(plant)s
        ORDER BY bi.item"""


@router.get("/assembly/{order_id}.pdf")
def assembly_pdf(order_id: str):
    """Montageunterlagen zu einem Auftrag: Kopf und Positionen live aus SAP, Stückliste/Bestand aus PostgreSQL."""
    _valid(order_id)
    heads = get("API_SALES_ORDER_SRV", "A_SalesOrder", {
        "$filter": f"SalesOrder eq '{order_id}'",
        "$select": "SalesOrder,SoldToParty,CreationDate,RequestedDeliveryDate"})
    if not heads:
        raise HTTPException(404, "Auftrag nicht gefunden")
    head = heads[0]
    items = get("API_SALES_ORDER_SRV", f"A_SalesOrder('{order_id}')/to_Item", {
        "$select": "SalesOrderItem,Material,SalesOrderItemText,RequestedQuantity,RequestedQuantityUnit"})
    from main import _customer_names, _odata_date  # spät importieren (main bindet diesen Router ein)

    customer = head["SoldToParty"]
    positions = []
    for i in items:
        q = float(i["RequestedQuantity"] or 0)
        comps = _run(COMPONENTS_SQL, {"qty": q, "material": i["Material"], "plant": PLANT})
        positions.append({"item": i["SalesOrderItem"], "material": i["Material"], "text": i["SalesOrderItemText"],
                          "quantity": q, "unit": i["RequestedQuantityUnit"],
                          "components": [{**c, "required": float(c["required"]), "stock": float(c["stock"])}
                                         for c in comps]})
    order = {"id": order_id, "customer": customer,
             "customerName": _customer_names({customer}).get(customer, customer),
             "date": date.fromisoformat(_odata_date(head["CreationDate"])),
             "requestedDate": date.fromisoformat(_odata_date(head["RequestedDeliveryDate"]))
             if head.get("RequestedDeliveryDate") else None,
             "plant": PLANT}
    pdf = pdfdocs.assembly_documents(order, _address(customer), positions)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="Montage_{order_id}.pdf"'})
