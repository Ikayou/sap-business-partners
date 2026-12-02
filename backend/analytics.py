"""SQL-Auswertungen auf den synchronisierten SAP-Daten (PostgreSQL).

Jede Antwort enthält auch die ausgeführte SQL-Abfrage ("sql"), damit sie im Frontend
nachvollziehbar ist.
"""
from datetime import date, timedelta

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
