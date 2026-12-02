-- Schema für die aus SAP synchronisierten Daten.
-- Wird beim ersten Start des Containers und bei jedem Sync ausgeführt (idempotent).

CREATE SCHEMA IF NOT EXISTS sap;

-- Kunden (Geschäftspartner, die als Auftraggeber vorkommen)
CREATE TABLE IF NOT EXISTS sap.customer (
    customer_id  text PRIMARY KEY,                -- BusinessPartner = SoldToParty
    name         text NOT NULL,
    updated_at   timestamptz NOT NULL DEFAULT now()
);

-- Auftragsköpfe (A_SalesOrder)
CREATE TABLE IF NOT EXISTS sap.sales_order (
    sales_order      text PRIMARY KEY,
    sold_to_party    text NOT NULL,
    creation_date    date NOT NULL,
    last_change      timestamptz NOT NULL,        -- LastChangeDateTime: Basis für den Delta-Sync
    net_amount       numeric(15,2) NOT NULL,
    currency         char(3) NOT NULL,
    sd_status        char(1) NOT NULL,            -- A offen, B in Bearbeitung, C abgeschlossen
    delivery_block   text NOT NULL DEFAULT '',
    sales_org        text NOT NULL DEFAULT '',
    customer_group   text NOT NULL DEFAULT '',
    synced_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sales_order_date_idx     ON sap.sales_order (currency, creation_date);
CREATE INDEX IF NOT EXISTS sales_order_customer_idx ON sap.sales_order (sold_to_party, creation_date);
CREATE INDEX IF NOT EXISTS sales_order_change_idx   ON sap.sales_order (last_change);

-- Auftragspositionen (A_SalesOrderItem)
CREATE TABLE IF NOT EXISTS sap.sales_order_item (
    sales_order     text NOT NULL REFERENCES sap.sales_order ON DELETE CASCADE,
    item            text NOT NULL,
    material        text NOT NULL DEFAULT '',
    item_text       text NOT NULL DEFAULT '',
    material_group  text NOT NULL DEFAULT '',
    quantity        numeric(15,3) NOT NULL DEFAULT 0,
    unit            text NOT NULL DEFAULT '',
    net_amount      numeric(15,2) NOT NULL DEFAULT 0,
    cost_amount     numeric(15,2) NOT NULL DEFAULT 0,  -- für die Marge
    currency        char(3) NOT NULL,
    PRIMARY KEY (sales_order, item)
);
CREATE INDEX IF NOT EXISTS sales_order_item_material_idx ON sap.sales_order_item (material);

-- Protokoll der Synchronisationsläufe
CREATE TABLE IF NOT EXISTS sap.sync_run (
    id           serial PRIMARY KEY,
    mode         text NOT NULL,                   -- initial | delta
    started_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    orders       integer NOT NULL DEFAULT 0,
    items        integer NOT NULL DEFAULT 0,
    status       text NOT NULL DEFAULT 'running', -- running | ok | error
    message      text
);

-- Fortschritt des Erstimports (monatsweise, damit ein Abbruch fortgesetzt werden kann)
CREATE TABLE IF NOT EXISTS sap.initial_load (
    month        date PRIMARY KEY,
    orders       integer NOT NULL,
    items        integer NOT NULL,
    loaded_at    timestamptz NOT NULL DEFAULT now()
);

-- Tägliche Momentaufnahme (Werte, die SAP nicht historisch liefert, z. B. Auftragsbestand)
CREATE TABLE IF NOT EXISTS sap.daily_snapshot (
    snapshot_date    date NOT NULL,
    currency         char(3) NOT NULL,
    backlog_total    numeric(15,2) NOT NULL,
    backlog_count    integer NOT NULL,
    backlog_blocked  integer NOT NULL,
    orders_30d       integer NOT NULL,
    total_30d        numeric(15,2) NOT NULL,
    active_customers_30d integer NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (snapshot_date, currency)
);

-- Tägliche RFM-Segmente je Kunde (um Segmentwechsel zu erkennen, z. B. Top-Kunde -> gefährdet)
CREATE TABLE IF NOT EXISTS sap.rfm_snapshot (
    snapshot_date  date NOT NULL,
    currency       char(3) NOT NULL,
    customer_id    text NOT NULL,
    segment        text NOT NULL,
    r              smallint NOT NULL,
    f              smallint NOT NULL,
    m              smallint NOT NULL,
    monetary       numeric(15,2) NOT NULL,
    PRIMARY KEY (snapshot_date, currency, customer_id)
);
