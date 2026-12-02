"""SQL-Auswertungen auf den synchronisierten SAP-Daten (PostgreSQL).

Jede Antwort enthält auch die ausgeführte SQL-Abfrage ("sql"), damit sie im Frontend
nachvollziehbar ist.
"""
from datetime import date, datetime, timedelta, timezone

import psycopg
from fastapi import APIRouter, HTTPException, Query

from db import DATABASE_URL, query

router = APIRouter(prefix="/api/analytics")


def _run(sql: str, params: dict) -> list[dict]:
    if not DATABASE_URL:
        raise HTTPException(503, "Keine Datenbank konfiguriert (DATABASE_URL in backend/.env)")
    try:
        return query(sql, params)
    except psycopg.OperationalError:
        raise HTTPException(503, "Datenbank nicht erreichbar – läuft der Container? (docker compose up -d)")


def _currency(currency: str | None) -> str:
    if currency:
        return currency
    rows = _run("SELECT currency FROM sap.sales_order GROUP BY currency ORDER BY count(*) DESC LIMIT 1", {})
    if not rows:
        raise HTTPException(404, "Noch keine Daten – bitte zuerst den Sync ausführen (python sync.py)")
    return rows[0]["currency"].strip()


def _period(months: int) -> tuple[date, date]:
    """Bis gestern, months Monate zurück."""
    to = date.today() - timedelta(days=1)
    start = (to.replace(day=1) - timedelta(days=31 * (months - 1))).replace(day=1)
    return start, to


def _clean(sql: str) -> str:
    return "\n".join(line[8:] if line.startswith(" " * 8) else line for line in sql.strip("\n").splitlines())


CURRENCY = Query(None, pattern=r"^[A-Z]{3}$")


# --- Status des Syncs ------------------------------------------------------------

@router.get("/status")
def status():
    rows = _run("""
        SELECT (SELECT count(*) FROM sap.sales_order)      AS orders,
               (SELECT count(*) FROM sap.sales_order_item) AS items,
               (SELECT count(*) FROM sap.customer)         AS customers,
               (SELECT min(creation_date) FROM sap.sales_order) AS data_from,
               (SELECT max(creation_date) FROM sap.sales_order) AS data_to,
               (SELECT row_to_json(r) FROM (SELECT mode, started_at, finished_at, status, orders, items, message
                                            FROM sap.sync_run ORDER BY id DESC LIMIT 1) r) AS last_run,
               (SELECT row_to_json(r) FROM (SELECT finished_at FROM sap.sync_run WHERE status = 'ok'
                                            ORDER BY id DESC LIMIT 1) r) AS last_ok
    """, {})
    return rows[0]


# --- ABC-Analyse -----------------------------------------------------------------

ABC_CUSTOMER = """
        WITH base AS (
            SELECT o.sold_to_party AS key, coalesce(c.name, o.sold_to_party) AS label,
                   sum(o.net_amount) AS revenue, NULL::numeric AS cost
            FROM sap.sales_order o
            LEFT JOIN sap.customer c ON c.customer_id = o.sold_to_party
            WHERE o.currency = %(currency)s AND o.creation_date BETWEEN %(from)s AND %(to)s
            GROUP BY 1, 2
        ),"""
ABC_PRODUCT = """
        WITH base AS (
            SELECT i.material AS key, max(i.item_text) AS label,
                   sum(i.net_amount) AS revenue, sum(i.cost_amount) AS cost
            FROM sap.sales_order_item i
            JOIN sap.sales_order o USING (sales_order)
            WHERE i.currency = %(currency)s AND o.creation_date BETWEEN %(from)s AND %(to)s
            GROUP BY 1
        ),"""
ABC_REST = """
        ranked AS (
            SELECT *,
                   row_number() OVER w                                  AS rank,
                   sum(revenue) OVER (w ROWS UNBOUNDED PRECEDING)       AS cum_revenue,  -- kumulierte Summe
                   sum(revenue) OVER ()                                 AS total
            FROM base
            WINDOW w AS (ORDER BY revenue DESC, key)
        )
        SELECT rank, key, label, revenue,
               round(100 * (revenue - cost) / nullif(revenue, 0), 1)    AS margin_pct,
               round(100 * revenue / total, 2)                          AS share,
               round(100 * cum_revenue / total, 2)                      AS cum_share,
               CASE WHEN cum_revenue - revenue < 0.80 * total THEN 'A'  -- bis 80 Prozent des Umsatzes
                    WHEN cum_revenue - revenue < 0.95 * total THEN 'B'  -- die nächsten 15 Prozent
                    ELSE 'C' END                                        AS class
        FROM ranked
        ORDER BY rank"""


@router.get("/abc")
def abc(dimension: str = Query("customer", pattern="^(customer|product)$"),
        months: int = Query(12, ge=1, le=36), currency: str | None = CURRENCY):
    cur = _currency(currency)
    start, to = _period(months)
    sql = (ABC_CUSTOMER if dimension == "customer" else ABC_PRODUCT) + ABC_REST
    rows = _run(sql, {"currency": cur, "from": start, "to": to})
    summary = {k: {"count": 0, "revenue": 0.0} for k in "ABC"}
    for r in rows:
        summary[r["class"]]["count"] += 1
        summary[r["class"]]["revenue"] += float(r["revenue"])
    return {"currency": cur, "dimension": dimension, "from": start, "to": to,
            "summary": summary, "items": rows, "sql": _clean(sql)}


# --- RFM-Analyse -----------------------------------------------------------------

RFM_SQL = """
        WITH per_customer AS (
            SELECT sold_to_party                      AS customer,
                   max(creation_date)                 AS last_order,
                   count(*)                           AS frequency,
                   sum(net_amount)                    AS monetary
            FROM sap.sales_order
            WHERE currency = %(currency)s AND creation_date BETWEEN %(from)s AND %(to)s
            GROUP BY sold_to_party
        ),
        scored AS (
            SELECT p.*, %(to)s::date - last_order     AS recency_days,
                   -- R über feste Schwellen (Tage seit letzter Bestellung), F und M in Quintilen
                   CASE WHEN %(to)s::date - last_order <= 7   THEN 5
                        WHEN %(to)s::date - last_order <= 30  THEN 4
                        WHEN %(to)s::date - last_order <= 90  THEN 3
                        WHEN %(to)s::date - last_order <= 180 THEN 2
                        ELSE 1 END                    AS r,
                   ntile(5) OVER (ORDER BY frequency) AS f,
                   ntile(5) OVER (ORDER BY monetary)  AS m
            FROM per_customer p
        )
        SELECT s.customer, coalesce(c.name, s.customer) AS name, s.last_order, s.recency_days,
               s.frequency, s.monetary, s.r, s.f, s.m,
               CASE WHEN r >= 4 AND f >= 4 AND m >= 4 THEN 'Top-Kunden'
                    WHEN r >= 4 AND f >= 3            THEN 'Treue Kunden'
                    WHEN r >= 4                       THEN 'Ausbaufähig'
                    WHEN r = 3                        THEN 'Nachlassend'
                    WHEN f >= 3 OR m >= 3             THEN 'Gefährdet'
                    ELSE 'Verloren' END               AS segment
        FROM scored s
        LEFT JOIN sap.customer c ON c.customer_id = s.customer
        ORDER BY s.monetary DESC"""

SEGMENTS = ["Top-Kunden", "Treue Kunden", "Ausbaufähig", "Nachlassend", "Gefährdet", "Verloren"]


@router.get("/rfm")
def rfm(months: int = Query(12, ge=1, le=36), currency: str | None = CURRENCY):
    cur = _currency(currency)
    start, to = _period(months)
    rows = _run(RFM_SQL, {"currency": cur, "from": start, "to": to})
    segments = {s: {"customers": 0, "monetary": 0.0} for s in SEGMENTS}
    for r in rows:
        segments[r["segment"]]["customers"] += 1
        segments[r["segment"]]["monetary"] += float(r["monetary"])
    return {"currency": cur, "from": start, "to": to,
            "segments": [{"segment": s, **v} for s, v in segments.items()],
            "customers": rows, "sql": _clean(RFM_SQL)}


# --- Kohortenanalyse -------------------------------------------------------------

COHORT_SQL = """
        WITH first_order AS (          -- Kohorte = Monat der ersten Bestellung
            SELECT sold_to_party AS customer, date_trunc('month', min(creation_date))::date AS cohort
            FROM sap.sales_order
            WHERE currency = %(currency)s
            GROUP BY sold_to_party
        ),
        active AS (                    -- in welchen Monaten hat der Kunde bestellt?
            SELECT DISTINCT sold_to_party AS customer, date_trunc('month', creation_date)::date AS month
            FROM sap.sales_order
            WHERE currency = %(currency)s
        )
        SELECT f.cohort,
               (12 * (extract(year FROM a.month) - extract(year FROM f.cohort))
                    + extract(month FROM a.month) - extract(month FROM f.cohort))::int AS month_offset,
               count(*) AS customers
        FROM first_order f
        JOIN active a USING (customer)
        WHERE f.cohort > (SELECT date_trunc('month', min(creation_date)) FROM sap.sales_order)
        GROUP BY f.cohort, month_offset
        ORDER BY f.cohort, month_offset"""


@router.get("/cohorts")
def cohorts(currency: str | None = CURRENCY):
    cur = _currency(currency)
    rows = _run(COHORT_SQL, {"currency": cur})
    by_cohort: dict[str, dict] = {}
    for r in rows:
        c = by_cohort.setdefault(r["cohort"].isoformat(), {"cohort": r["cohort"], "size": 0, "retention": []})
        if r["month_offset"] == 0:
            c["size"] = r["customers"]
        c["retention"].append({"offset": r["month_offset"], "customers": r["customers"]})
    first = _run("SELECT min(creation_date) AS d FROM sap.sales_order", {})[0]["d"]
    return {"currency": cur, "dataFrom": first, "cohorts": list(by_cohort.values()), "sql": _clean(COHORT_SQL)}


# --- Monatstrend mit Vorjahr und gleitendem Durchschnitt ---------------------------

TREND_SQL = """
        WITH months AS (               -- lückenlose Monatsreihe, damit LAG(…, 12) genau ein Jahr zurückgeht
            SELECT generate_series(date_trunc('month', min(creation_date)),
                                   date_trunc('month', %(to)s::date), interval '1 month')::date AS month
            FROM sap.sales_order
        ),
        orders AS (
            SELECT date_trunc('month', creation_date)::date AS month, sum(net_amount) AS revenue, count(*) AS orders
            FROM sap.sales_order
            WHERE currency = %(currency)s AND creation_date <= %(to)s
            GROUP BY 1
        ),
        margin AS (
            SELECT date_trunc('month', o.creation_date)::date AS month,
                   sum(i.net_amount - i.cost_amount) AS gross_profit, sum(i.net_amount) AS item_revenue
            FROM sap.sales_order_item i JOIN sap.sales_order o USING (sales_order)
            WHERE i.currency = %(currency)s AND o.creation_date <= %(to)s
            GROUP BY 1
        )
        SELECT m.month,
               coalesce(o.revenue, 0)                                              AS revenue,
               coalesce(o.orders, 0)                                               AS orders,
               round(avg(coalesce(o.revenue, 0)) OVER (ORDER BY m.month
                     ROWS BETWEEN 2 PRECEDING AND CURRENT ROW), 2)                 AS moving_avg_3m,
               lag(o.revenue, 12) OVER (ORDER BY m.month)                          AS revenue_prev_year,
               round(100 * (o.revenue / nullif(lag(o.revenue, 12) OVER (ORDER BY m.month), 0) - 1), 1)
                                                                                   AS yoy_pct,
               round(100 * g.gross_profit / nullif(g.item_revenue, 0), 1)          AS margin_pct
        FROM months m
        LEFT JOIN orders o USING (month)
        LEFT JOIN margin g USING (month)
        ORDER BY m.month"""


@router.get("/trend")
def trend(currency: str | None = CURRENCY):
    cur = _currency(currency)
    to = date.today() - timedelta(days=1)
    rows = _run(TREND_SQL, {"currency": cur, "to": to})
    # Laufender Monat ist unvollständig: kein Vorjahresvergleich, nicht im gleitenden Durchschnitt
    partial = (to + timedelta(days=1)).month == to.month
    for r in rows:
        r["partial"] = partial and r["month"] == to.replace(day=1)
        if r["partial"]:
            r["yoy_pct"] = r["moving_avg_3m"] = None
    return {"currency": cur, "to": to, "months": rows, "sql": _clean(TREND_SQL)}


# --- Tägliche Momentaufnahmen ------------------------------------------------------

SNAPSHOT_SQL = """
        SELECT snapshot_date, backlog_total, backlog_count, backlog_blocked,
               orders_30d, total_30d, active_customers_30d
        FROM sap.daily_snapshot
        WHERE currency = %(currency)s
        ORDER BY snapshot_date"""


@router.get("/snapshots")
def snapshots(currency: str | None = CURRENCY):
    cur = _currency(currency)
    return {"currency": cur, "items": _run(SNAPSHOT_SQL, {"currency": cur}), "sql": _clean(SNAPSHOT_SQL)}


# --- Tagesbericht für die Geschäftsführung (n8n) -------------------------------------

BRIEFING_DAYS = 30            # Auftragseingang, Konzentration, aktive Kunden
BACKLOG_DAYS = 90             # Auftragsbestand: nicht abgeschlossene Aufträge dieser Tage
INACTIVE_LOOKBACK = 90        # inaktiv = in den 90 Tagen davor bestellt, in den letzten 30 nicht
NEW_LOOKBACK = 365            # neu = im Jahr davor keine Bestellung
SYNC_MAX_AGE_HOURS = 30       # älterer Sync -> Warnung im Bericht
SEGMENT_RANK = {s: i for i, s in enumerate(SEGMENTS)}   # 0 = beste

BRIEFING_SQL = {
    "kpi": """
        SELECT count(*)        FILTER (WHERE creation_date >= %(cur_from)s)                       AS cur_count,
               coalesce(sum(net_amount) FILTER (WHERE creation_date >= %(cur_from)s), 0)          AS cur_total,
               count(*)        FILTER (WHERE creation_date >= %(cur_from)s AND delivery_block <> '') AS cur_blocked,
               count(*)        FILTER (WHERE creation_date <  %(cur_from)s)                       AS prev_count,
               coalesce(sum(net_amount) FILTER (WHERE creation_date <  %(cur_from)s), 0)          AS prev_total,
               count(*)        FILTER (WHERE creation_date <  %(cur_from)s AND delivery_block <> '') AS prev_blocked
        FROM sap.sales_order
        WHERE currency = %(currency)s AND creation_date BETWEEN %(prev_from)s AND %(to)s""",
    "month": """
        SELECT count(*)        FILTER (WHERE creation_date >= %(m_from)s)                         AS cur_count,
               coalesce(sum(net_amount) FILTER (WHERE creation_date >= %(m_from)s), 0)            AS cur_total,
               count(*)        FILTER (WHERE creation_date BETWEEN %(pm_from)s AND %(pm_to)s)     AS prev_count,
               coalesce(sum(net_amount) FILTER (WHERE creation_date BETWEEN %(pm_from)s AND %(pm_to)s), 0) AS prev_total
        FROM sap.sales_order
        WHERE currency = %(currency)s AND creation_date BETWEEN %(pm_from)s AND %(to)s""",
    "backlog": """
        SELECT count(*)                                        AS count,
               coalesce(sum(net_amount), 0)                    AS total,
               count(*) FILTER (WHERE sd_status = 'A')         AS open,
               count(*) FILTER (WHERE sd_status = 'B')         AS in_process,
               count(*) FILTER (WHERE delivery_block <> '')    AS blocked
        FROM sap.sales_order
        WHERE currency = %(currency)s AND sd_status IN ('A', 'B')
          AND creation_date BETWEEN %(backlog_from)s AND %(to)s""",
    "top_customers": """
        WITH per_customer AS (
            SELECT sold_to_party, sum(net_amount) AS total
            FROM sap.sales_order
            WHERE currency = %(currency)s AND creation_date BETWEEN %(cur_from)s AND %(to)s
            GROUP BY sold_to_party
        )
        SELECT p.sold_to_party AS customer, coalesce(c.name, p.sold_to_party) AS name, p.total,
               round(100 * p.total / sum(p.total) OVER (), 1) AS share,
               count(*) OVER ()                               AS customers
        FROM per_customer p LEFT JOIN sap.customer c ON c.customer_id = p.sold_to_party
        ORDER BY p.total DESC, p.sold_to_party
        LIMIT 3""",
    "top_products": """
        WITH per_product AS (
            SELECT i.material, max(i.item_text) AS text, sum(i.net_amount) AS total, sum(i.cost_amount) AS cost
            FROM sap.sales_order_item i JOIN sap.sales_order o USING (sales_order)
            WHERE i.currency = %(currency)s AND o.creation_date BETWEEN %(cur_from)s AND %(to)s
            GROUP BY i.material
        )
        SELECT material, text, total,
               round(100 * total / nullif(sum(total) OVER (), 0), 1)   AS share,
               round(100 * (total - cost) / nullif(total, 0), 1)       AS margin_pct
        FROM per_product
        ORDER BY total DESC, material
        LIMIT 3""",
    "large_orders": """
        SELECT o.sales_order AS id, o.sold_to_party AS customer, coalesce(c.name, o.sold_to_party) AS name,
               o.net_amount AS amount, o.sd_status AS status, count(*) OVER () AS count
        FROM sap.sales_order o LEFT JOIN sap.customer c ON c.customer_id = o.sold_to_party
        WHERE o.currency = %(currency)s AND o.creation_date = %(to)s AND o.net_amount >= %(large_from)s
        ORDER BY o.net_amount DESC
        LIMIT 10""",
    "new_customers": """
        SELECT o.sold_to_party AS customer, coalesce(c.name, o.sold_to_party) AS name,
               min(o.creation_date) AS first_order, sum(o.net_amount) AS total
        FROM sap.sales_order o LEFT JOIN sap.customer c ON c.customer_id = o.sold_to_party
        WHERE o.currency = %(currency)s AND o.creation_date BETWEEN %(cur_from)s AND %(to)s
          AND NOT EXISTS (SELECT 1 FROM sap.sales_order p
                          WHERE p.sold_to_party = o.sold_to_party
                            AND p.creation_date >= %(new_from)s AND p.creation_date < %(cur_from)s)
        GROUP BY o.sold_to_party, c.name
        ORDER BY total DESC""",
    "inactive_customers": """
        SELECT o.sold_to_party AS customer, coalesce(c.name, o.sold_to_party) AS name,
               max(o.creation_date) AS last_order, sum(o.net_amount) AS previous_total
        FROM sap.sales_order o LEFT JOIN sap.customer c ON c.customer_id = o.sold_to_party
        WHERE o.currency = %(currency)s AND o.creation_date >= %(inactive_from)s AND o.creation_date < %(cur_from)s
          AND NOT EXISTS (SELECT 1 FROM sap.sales_order r
                          WHERE r.sold_to_party = o.sold_to_party AND r.currency = %(currency)s
                            AND r.creation_date BETWEEN %(cur_from)s AND %(to)s)
        GROUP BY o.sold_to_party, c.name
        ORDER BY previous_total DESC""",
    "rfm_changes": """
        WITH compare AS (           -- Vergleichstag: vor 7 Tagen oder, falls es den nicht gibt, der letzte davor
            SELECT coalesce(
                (SELECT max(snapshot_date) FROM sap.rfm_snapshot
                 WHERE currency = %(currency)s AND snapshot_date <= %(to)s::date - 7),
                (SELECT max(snapshot_date) FROM sap.rfm_snapshot
                 WHERE currency = %(currency)s AND snapshot_date < %(to)s)) AS d
        )
        SELECT compare.d AS compare_date, n.customer_id AS customer, coalesce(c.name, n.customer_id) AS name,
               o.segment AS before, n.segment AS now, n.monetary
        FROM compare
        JOIN sap.rfm_snapshot n ON n.snapshot_date = %(to)s AND n.currency = %(currency)s
        JOIN sap.rfm_snapshot o ON o.snapshot_date = compare.d AND o.currency = %(currency)s
                               AND o.customer_id = n.customer_id
        LEFT JOIN sap.customer c ON c.customer_id = n.customer_id
        WHERE o.segment <> n.segment
        ORDER BY n.monetary DESC""",
    "sync": """
        SELECT (SELECT max(creation_date) FROM sap.sales_order)                          AS data_to,
               (SELECT max(finished_at) FROM sap.sync_run WHERE status = 'ok')            AS last_ok,
               (SELECT status  FROM sap.sync_run ORDER BY id DESC LIMIT 1)                AS last_status,
               (SELECT message FROM sap.sync_run ORDER BY id DESC LIMIT 1)                AS last_message,
               (SELECT max(snapshot_date) FROM sap.rfm_snapshot WHERE currency = %(currency)s) AS rfm_date,
               coalesce((SELECT max(snapshot_date) FROM sap.rfm_snapshot
                         WHERE currency = %(currency)s AND snapshot_date <= %(to)s::date - 7),
                        (SELECT max(snapshot_date) FROM sap.rfm_snapshot
                         WHERE currency = %(currency)s AND snapshot_date < %(to)s))        AS rfm_compare""",
}


def _f(v) -> float:
    return float(v or 0)


def _pct_change(cur: float, prev: float) -> float | None:
    return round((cur - prev) / prev * 100, 1) if prev else None


briefing_router = APIRouter()


@briefing_router.get("/api/briefing")
def briefing_endpoint(ref: str | None = None, currency: str | None = CURRENCY,
                   large_from: float = Query(100000, ge=0)):
    return briefing(ref, currency, large_from)


def briefing(ref: str | None = None, currency: str | None = None, large_from: float = 100000):
    """Alle Kennzahlen für den täglichen Bericht, berechnet in PostgreSQL. Stichtag: standardmäßig gestern."""
    try:
        to = date.fromisoformat(ref) if ref else date.today() - timedelta(days=1)
    except ValueError:
        raise HTTPException(400, "Ungültiges Datum (JJJJ-MM-TT)")
    cur = _currency(currency)
    cur_from = to - timedelta(days=BRIEFING_DAYS - 1)
    prev_to = cur_from - timedelta(days=1)
    prev_from = prev_to - timedelta(days=BRIEFING_DAYS - 1)
    m_from = to.replace(day=1)
    pm_to_full = m_from - timedelta(days=1)
    pm_from = pm_to_full.replace(day=1)
    pm_to = min(pm_from + timedelta(days=to.day - 1), pm_to_full)
    p = {"currency": cur, "to": to, "cur_from": cur_from, "prev_from": prev_from,
         "m_from": m_from, "pm_from": pm_from, "pm_to": pm_to,
         "backlog_from": to - timedelta(days=BACKLOG_DAYS - 1), "large_from": large_from,
         "new_from": cur_from - timedelta(days=NEW_LOOKBACK),
         "inactive_from": cur_from - timedelta(days=INACTIVE_LOOKBACK)}
    r = {name: _run(sql, p) for name, sql in BRIEFING_SQL.items()}

    k, m, b, s = r["kpi"][0], r["month"][0], r["backlog"][0], r["sync"][0]
    period = lambda f, t, total, count, blocked=None: {
        "from": f, "to": t, "total": _f(total), "count": count,
        "average": round(_f(total) / count, 2) if count else 0.0,
        **({"blocked": blocked} if blocked is not None else {})}
    top = r["top_customers"]
    large = r["large_orders"]

    # Segmentwechsel: schlechter (z. B. Top-Kunden -> Gefährdet) oder besser
    changes = r["rfm_changes"]
    down = [c for c in changes if SEGMENT_RANK[c["now"]] > SEGMENT_RANK[c["before"]]]
    up = [c for c in changes if SEGMENT_RANK[c["now"]] < SEGMENT_RANK[c["before"]]]

    # Ist der Sync aktuell? (sonst stimmen die Zahlen nicht)
    warnings = []
    last_ok = s["last_ok"]
    if s["last_status"] == "error":
        warnings.append(f"Letzter Sync fehlgeschlagen: {s['last_message'] or 'unbekannter Fehler'}")
    if not last_ok or (datetime.now(timezone.utc) - last_ok).total_seconds() > SYNC_MAX_AGE_HOURS * 3600:
        warnings.append(f"Kein erfolgreicher Sync seit {SYNC_MAX_AGE_HOURS} Stunden"
                        + (f" (zuletzt {last_ok:%d.%m.%Y %H:%M} UTC)" if last_ok else ""))
    if s["data_to"] and s["data_to"] < to:
        warnings.append(f"Daten nur bis {s['data_to']:%d.%m.%Y}, Stichtag ist {to:%d.%m.%Y}")
    if s["rfm_date"] != to:
        warnings.append("Keine RFM-Momentaufnahme für den Stichtag (Segmentwechsel fehlen)")

    return {
        "source": "postgres",
        "currency": cur,
        "refDate": to,
        "kpi": {"days": BRIEFING_DAYS,
                "current": period(cur_from, to, k["cur_total"], k["cur_count"], k["cur_blocked"]),
                "previous": period(prev_from, prev_to, k["prev_total"], k["prev_count"], k["prev_blocked"]),
                "changePct": _pct_change(_f(k["cur_total"]), _f(k["prev_total"]))},
        "monthToDate": {"current": period(m_from, to, m["cur_total"], m["cur_count"]),
                        "previous": period(pm_from, pm_to, m["prev_total"], m["prev_count"]),
                        "changePct": _pct_change(_f(m["cur_total"]), _f(m["prev_total"]))},
        "backlog": {"from": p["backlog_from"], "days": BACKLOG_DAYS, "total": _f(b["total"]), "count": b["count"],
                    "open": b["open"], "inProcess": b["in_process"], "blocked": b["blocked"]},
        "concentration": {
            "customers": top[0]["customers"] if top else 0,
            "top1Share": _f(top[0]["share"]) if top else 0.0,
            "top3Share": round(sum(_f(t["share"]) for t in top), 1),
            "top3": [{"customer": t["customer"], "name": t["name"], "total": _f(t["total"]), "share": _f(t["share"])}
                     for t in top]},
        "topProducts": [{"material": t["material"], "text": t["text"], "total": _f(t["total"]),
                         "share": _f(t["share"]), "marginPct": t["margin_pct"]} for t in r["top_products"]],
        "largeOrders": {"threshold": large_from, "count": large[0]["count"] if large else 0,
                        "items": [{"id": o["id"], "customer": o["customer"], "name": o["name"],
                                   "amount": _f(o["amount"]), "status": o["status"]} for o in large]},
        "newCustomers": {"lookbackDays": NEW_LOOKBACK, "count": len(r["new_customers"]),
                         "items": r["new_customers"][:10]},
        "inactiveCustomers": {"inactiveDays": BRIEFING_DAYS, "count": len(r["inactive_customers"]),
                              "items": r["inactive_customers"][:10]},
        "rfmChanges": {"compareDate": s["rfm_compare"],
                       "downgrades": len(down), "upgrades": len(up), "items": down[:10]},
        "sync": {"lastOk": last_ok, "lastStatus": s["last_status"], "dataTo": s["data_to"]},
        "warnings": warnings,
    }
