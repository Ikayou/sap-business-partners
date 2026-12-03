"""SAP-Aufträge in die PostgreSQL-Datenbank übernehmen (ETL).

    python sync.py              # Erstimport (fehlende Monate), dann Delta und Tages-Snapshot
    python sync.py --months 12  # Erstimport nur für die letzten 12 Monate

Erstimport: monatsweise (Aufträge + Positionen). Ein abgebrochener Lauf wird beim
nächsten Start fortgesetzt, fertige Monate stehen in sap.initial_load.
Delta: alle Aufträge mit LastChangeDateTime nach dem letzten Stand (minus Sicherheitsabstand).
"""
import argparse
import re
import sys
from datetime import date, datetime, timedelta, timezone

from db import connect, ensure_schema
from main import _customer_names, _odata_date
from sap_client import get_page

SERVICE = "API_SALES_ORDER_SRV"
PAGE = 5000
DELTA_OVERLAP = timedelta(days=1)   # Sicherheitsabstand gegen Uhr-/Zeitzonenunterschiede

ORDER_FIELDS = ("SalesOrder,SoldToParty,CreationDate,LastChangeDateTime,TotalNetAmount,TransactionCurrency,"
                "OverallSDProcessStatus,DeliveryBlockReason,SalesOrganization,CustomerGroup")
ITEM_FIELDS = ("SalesOrder,SalesOrderItem,Material,SalesOrderItemText,MaterialGroup,RequestedQuantity,"
               "RequestedQuantityUnit,NetAmount,CostAmount,TransactionCurrency")


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def _timestamp(value: str) -> datetime:
    ms = int(re.search(r"\d+", value).group())
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def _fetch(entity: str, params: dict) -> list[dict]:
    """Alle Seiten laden (stabile Sortierung über den Schlüssel)."""
    rows, total = get_page(SERVICE, entity, {**params, "$top": PAGE, "$skip": 0})
    while len(rows) < total:
        more, _ = get_page(SERVICE, entity, {**params, "$top": PAGE, "$skip": len(rows)})
        if not more:
            break
        rows += more
    return rows


def _day(d: date) -> str:
    return f"datetime'{d.isoformat()}T00:00:00'"


def fetch_orders(flt: str) -> list[tuple]:
    rows = _fetch("A_SalesOrder", {"$select": ORDER_FIELDS, "$filter": flt, "$orderby": "SalesOrder"})
    return [(r["SalesOrder"], r["SoldToParty"], _odata_date(r["CreationDate"]), _timestamp(r["LastChangeDateTime"]),
             r["TotalNetAmount"] or 0, r["TransactionCurrency"], r["OverallSDProcessStatus"] or "",
             r["DeliveryBlockReason"] or "", r["SalesOrganization"] or "", r["CustomerGroup"] or "")
            for r in rows]


def fetch_items(flt: str) -> list[tuple]:
    rows = _fetch("A_SalesOrderItem", {"$select": ITEM_FIELDS, "$filter": flt,
                                       "$orderby": "SalesOrder,SalesOrderItem"})
    return [(r["SalesOrder"], r["SalesOrderItem"], r["Material"] or "", r["SalesOrderItemText"] or "",
             r["MaterialGroup"] or "", r["RequestedQuantity"] or 0, r["RequestedQuantityUnit"] or "",
             r["NetAmount"] or 0, r["CostAmount"] or 0, r["TransactionCurrency"])
            for r in rows]


def save(conn, orders: list[tuple], items: list[tuple]) -> None:
    """Aufträge upserten, Positionen dieser Aufträge ersetzen (gelöschte Positionen verschwinden)."""
    with conn.cursor() as cur:
        cur.executemany("""
            INSERT INTO sap.sales_order (sales_order, sold_to_party, creation_date, last_change, net_amount, currency,
                                         sd_status, delivery_block, sales_org, customer_group)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (sales_order) DO UPDATE SET
                sold_to_party = EXCLUDED.sold_to_party, creation_date = EXCLUDED.creation_date,
                last_change = EXCLUDED.last_change, net_amount = EXCLUDED.net_amount, currency = EXCLUDED.currency,
                sd_status = EXCLUDED.sd_status, delivery_block = EXCLUDED.delivery_block,
                sales_org = EXCLUDED.sales_org, customer_group = EXCLUDED.customer_group, synced_at = now()
        """, orders)
        ids = [o[0] for o in orders]
        cur.execute("DELETE FROM sap.sales_order_item WHERE sales_order = ANY(%s)", (ids,))
        known = set(ids)
        cur.executemany("""
            INSERT INTO sap.sales_order_item (sales_order, item, material, item_text, material_group, quantity, unit,
                                              net_amount, cost_amount, currency)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, [i for i in items if i[0] in known])


def sync_customers(conn) -> int:
    """Namen für Auftraggeber nachladen, die noch nicht in sap.customer stehen."""
    missing = [r["sold_to_party"] for r in conn.execute("""
        SELECT DISTINCT o.sold_to_party FROM sap.sales_order o
        LEFT JOIN sap.customer c ON c.customer_id = o.sold_to_party
        WHERE c.customer_id IS NULL""")]
    if not missing:
        return 0
    names = _customer_names(set(missing))
    conn.cursor().executemany(
        "INSERT INTO sap.customer (customer_id, name) VALUES (%s, %s) "
        "ON CONFLICT (customer_id) DO UPDATE SET name = EXCLUDED.name, updated_at = now()",
        [(c, names.get(c) or c) for c in missing])
    return len(missing)


def _months(count: int) -> list[date]:
    first = date.today().replace(day=1)
    months = []
    for _ in range(count):
        months.append(first)
        first = (first - timedelta(days=1)).replace(day=1)
    return sorted(months)


def initial_load(conn, months: int) -> tuple[int, int]:
    done = {r["month"] for r in conn.execute("SELECT month FROM sap.initial_load")}
    total_o = total_i = 0
    for m in _months(months):
        if m in done:
            continue
        nxt = (m + timedelta(days=32)).replace(day=1)
        period = f"CreationDate ge {_day(m)} and CreationDate lt {_day(nxt)}"
        orders = fetch_orders(period)
        items = fetch_items(" and ".join(f"to_SalesOrder/{p}" for p in period.split(" and ")))
        with conn.transaction():
            save(conn, orders, items)
            # auch der laufende Monat gilt als fertig: neue Aufträge kommen danach über das Delta
            conn.execute("INSERT INTO sap.initial_load (month, orders, items) VALUES (%s, %s, %s)",
                             (m, len(orders), len(items)))
        log(f"Erstimport {m:%Y-%m}: {len(orders)} Aufträge, {len(items)} Positionen")
        total_o += len(orders)
        total_i += len(items)
    return total_o, total_i


def delta(conn, months: int) -> tuple[int, int]:
    row = conn.execute("SELECT max(last_change) AS wm FROM sap.sales_order").fetchone()
    if not row["wm"]:
        return 0, 0
    since = (row["wm"] - DELTA_OVERLAP).astimezone(timezone.utc)
    start = _months(months)[0]   # nur Aufträge im synchronisierten Zeitraum
    flt = (f"LastChangeDateTime gt datetimeoffset'{since:%Y-%m-%dT%H:%M:%S}Z' "
           f"and CreationDate ge {_day(start)}")
    orders = fetch_orders(flt)
    if not orders:
        return 0, 0
    items = fetch_items(" and ".join(f"to_SalesOrder/{p}" for p in flt.split(" and ")))
    with conn.transaction():
        save(conn, orders, items)
    return len(orders), len(items)


def snapshot(conn) -> None:
    """Momentaufnahme für gestern (je Währung) – Auftragsbestand ändert sich über die Zeit."""
    conn.execute("""
        WITH ref AS (SELECT (current_date - 1) AS d)
        INSERT INTO sap.daily_snapshot (snapshot_date, currency, backlog_total, backlog_count, backlog_blocked,
                                        orders_30d, total_30d, active_customers_30d)
        SELECT ref.d, o.currency,
               coalesce(sum(o.net_amount) FILTER (WHERE o.sd_status IN ('A', 'B') AND o.creation_date > ref.d - 90), 0),
               count(*)                   FILTER (WHERE o.sd_status IN ('A', 'B') AND o.creation_date > ref.d - 90),
               count(*)                   FILTER (WHERE o.sd_status IN ('A', 'B') AND o.creation_date > ref.d - 90
                                                    AND o.delivery_block <> ''),
               count(*)                   FILTER (WHERE o.creation_date > ref.d - 30),
               coalesce(sum(o.net_amount) FILTER (WHERE o.creation_date > ref.d - 30), 0),
               count(DISTINCT o.sold_to_party) FILTER (WHERE o.creation_date > ref.d - 30)
        FROM sap.sales_order o, ref
        WHERE o.creation_date <= ref.d AND o.creation_date > ref.d - 90
        GROUP BY ref.d, o.currency
        ON CONFLICT (snapshot_date, currency) DO UPDATE SET
            backlog_total = EXCLUDED.backlog_total, backlog_count = EXCLUDED.backlog_count,
            backlog_blocked = EXCLUDED.backlog_blocked, orders_30d = EXCLUDED.orders_30d,
            total_30d = EXCLUDED.total_30d, active_customers_30d = EXCLUDED.active_customers_30d,
            created_at = now()
    """)


# --- Stammdaten für die Bedarfsplanung --------------------------------------------

PLANT = "1710"                 # Werk der Kundenaufträge (Verkaufsorganisation 1710)
MASTER_DAYS = 120              # Materialien aus Aufträgen dieses Zeitraums
BOM_SERVICE = "API_BILL_OF_MATERIAL_SRV;v=0002"


def _chunks(values: list[str], size: int = 25):
    for i in range(0, len(values), size):
        yield values[i:i + size]


def _or_eq(field: str, values: list[str]) -> str:
    return "(" + " or ".join(f"{field} eq '{v}'" for v in values) + ")"


def _fetch_from(service: str, entity: str, params: dict) -> list[dict]:
    rows, total = get_page(service, entity, {**params, "$top": PAGE, "$skip": 0})
    while len(rows) < total:
        more, _ = get_page(service, entity, {**params, "$top": PAGE, "$skip": len(rows)})
        if not more:
            break
        rows += more
    return rows


def sync_master(conn) -> dict:
    """Stücklisten, Bestand und offene Bestellungen für die verkauften Materialien (komplett ersetzen)."""
    materials = [r["material"] for r in conn.execute("""
        SELECT DISTINCT i.material FROM sap.sales_order_item i JOIN sap.sales_order o USING (sales_order)
        WHERE o.creation_date > current_date - %s AND i.material <> '' ORDER BY 1""", (MASTER_DAYS,))]

    headers, items = [], []
    for chunk in _chunks(materials):
        flt = f"{_or_eq('Material', chunk)} and Plant eq '{PLANT}' and BillOfMaterialVariantUsage eq '1'"
        for h in _fetch_from(BOM_SERVICE, "MaterialBOM", {"$filter": flt, "$orderby": "Material,BillOfMaterialVariant"}):
            if h["IsMarkedForDeletion"] or h["BillOfMaterialVariant"] != "1":
                continue
            headers.append((h["Material"], h["Plant"], h["BOMHeaderQuantityInBaseUnit"] or 1, h["BOMHeaderBaseUnit"]))
        for i in _fetch_from(BOM_SERVICE, "MaterialBOMItem", {
                "$filter": f"{_or_eq('Material', chunk)} and Plant eq '{PLANT}' and BillOfMaterialVariant eq '1'"
                           " and BillOfMaterialItemCategory eq 'L'",
                "$orderby": "Material,BillOfMaterialItemNodeNumber"}):
            items.append((i["Material"], i["Plant"], i["BillOfMaterialItemNodeNumber"], i["BillOfMaterialComponent"],
                          i["ComponentDescription"] or "", i["BillOfMaterialItemQuantity"] or 0,
                          i["BillOfMaterialItemUnit"] or ""))
    with_bom = {h[0] for h in headers}
    items = [i for i in items if i[0] in with_bom]
    components = sorted({i[3] for i in items})
    scope = sorted(set(materials) | set(components))

    stock: dict[tuple, list] = {}
    for chunk in _chunks(scope):
        for r in _fetch_from("API_MATERIAL_STOCK_SRV", "A_MatlStkInAcctMod", {
                "$filter": f"{_or_eq('Material', chunk)} and Plant eq '{PLANT}' and InventoryStockType eq '01'",
                "$select": "Material,Plant,MaterialBaseUnit,MatlWrhsStkQtyInMatlBaseUnit",
                "$orderby": "Material,StorageLocation"}):
            key = (r["Material"], r["Plant"])
            stock.setdefault(key, [0.0, r["MaterialBaseUnit"]])[0] += float(r["MatlWrhsStkQtyInMatlBaseUnit"] or 0)

    purchase = []
    for chunk in _chunks(scope, 15):
        for r in _fetch_from("API_PURCHASEORDER_PROCESS_SRV", "A_PurchaseOrderItem", {
                "$filter": f"{_or_eq('Material', chunk)} and Plant eq '{PLANT}' and IsCompletelyDelivered eq false"
                           " and PurchasingDocumentDeletionCode eq ''",
                "$select": "PurchaseOrder,PurchaseOrderItem,Material,Plant,OrderQuantity,PurchaseOrderQuantityUnit",
                "$orderby": "PurchaseOrder,PurchaseOrderItem"}):
            # Teillieferungen liefert die API nicht: offene Menge = Bestellmenge (vereinfachend)
            purchase.append((r["PurchaseOrder"], r["PurchaseOrderItem"], r["Material"], r["Plant"],
                             r["OrderQuantity"] or 0, r["PurchaseOrderQuantityUnit"] or ""))

    with conn.transaction():
        conn.execute("TRUNCATE sap.bom, sap.bom_item, sap.stock, sap.purchase_order_item")
        cur = conn.cursor()
        cur.executemany("INSERT INTO sap.bom VALUES (%s, %s, %s, %s)", headers)
        cur.executemany("INSERT INTO sap.bom_item VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", items)
        cur.executemany("INSERT INTO sap.stock VALUES (%s, %s, %s, %s)",
                        [(m, p, round(q, 3), u) for (m, p), (q, u) in stock.items()])
        cur.executemany("INSERT INTO sap.purchase_order_item VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                        purchase)
    return {"boms": len(headers), "bomItems": len(items), "stock": len(stock), "purchaseItems": len(purchase)}


def rfm_snapshot(conn) -> None:
    """RFM-Segmente für gestern speichern (je Währung), Basis: letzte 12 Monate."""
    from analytics import RFM_SQL  # gleiche Logik wie die Auswertung im Frontend

    to = date.today() - timedelta(days=1)
    start = (to.replace(day=1) - timedelta(days=31 * 11)).replace(day=1)
    currencies = [r["currency"] for r in conn.execute(
        "SELECT DISTINCT currency FROM sap.sales_order WHERE creation_date BETWEEN %s AND %s", (start, to))]
    for cur in currencies:
        rows = conn.execute(RFM_SQL, {"currency": cur, "from": start, "to": to}).fetchall()
        with conn.transaction():
            conn.execute("DELETE FROM sap.rfm_snapshot WHERE snapshot_date = %s AND currency = %s", (to, cur))
            conn.cursor().executemany(
                "INSERT INTO sap.rfm_snapshot (snapshot_date, currency, customer_id, segment, r, f, m, monetary) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [(to, cur, r["customer"], r["segment"], r["r"], r["f"], r["m"], r["monetary"]) for r in rows])


def main() -> int:
    parser = argparse.ArgumentParser(description="SAP-Aufträge nach PostgreSQL synchronisieren")
    parser.add_argument("--months", type=int, default=24, help="Zeitraum des Erstimports in Monaten (Standard: 24)")
    args = parser.parse_args()

    with connect() as conn:
        conn.autocommit = True
        ensure_schema(conn)
        first = conn.execute("SELECT count(*) AS n FROM sap.initial_load").fetchone()["n"] < args.months
        run_id = conn.execute("INSERT INTO sap.sync_run (mode) VALUES (%s) RETURNING id",
                              ("initial" if first else "delta",)).fetchone()["id"]
        try:
            o1, i1 = initial_load(conn, args.months)
            o2, i2 = delta(conn, args.months)
            customers = sync_customers(conn)
            snapshot(conn)
            rfm_snapshot(conn)
            master = sync_master(conn)
            log(f"Stammdaten: {master}")
            conn.execute("UPDATE sap.sync_run SET finished_at = now(), status = 'ok', orders = %s, items = %s, "
                         "message = %s WHERE id = %s",
                         (o1 + o2, i1 + i2, f"{customers} neue Kunden", run_id))
            log(f"Fertig: Erstimport {o1}/{i1}, Delta {o2}/{i2} (Aufträge/Positionen), {customers} neue Kunden")
            return 0
        except Exception as exc:  # Fehler protokollieren, Lauf als fehlgeschlagen markieren
            conn.execute("UPDATE sap.sync_run SET finished_at = now(), status = 'error', message = %s WHERE id = %s",
                         (str(exc)[:500], run_id))
            log(f"Fehler: {exc}")
            return 1


if __name__ == "__main__":
    sys.exit(main())
