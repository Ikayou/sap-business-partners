// Auswertungen aus der PostgreSQL-Datenbank (synchronisierte SAP-Daten, siehe backend/sync.py)
import { useState } from "react";
import {
  Bar, CartesianGrid, ComposedChart, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { fmt, money, useFetch } from "./api";

type Status = {
  orders: number; items: number; customers: number; data_from: string | null; data_to: string | null;
  last_ok: { finished_at: string } | null;
};
type TrendMonth = {
  month: string; revenue: number; orders: number; moving_avg_3m: number | null;
  revenue_prev_year: number | null; yoy_pct: number | null; margin_pct: number | null; partial: boolean;
};
type Trend = { currency: string; months: TrendMonth[]; sql: string };
type AbcItem = {
  rank: number; key: string; label: string; revenue: number; margin_pct: number | null;
  share: number; cum_share: number; class: "A" | "B" | "C";
};
type Abc = {
  currency: string; from: string; to: string;
  summary: Record<"A" | "B" | "C", { count: number; revenue: number }>; items: AbcItem[]; sql: string;
};
type RfmCustomer = {
  customer: string; name: string; last_order: string; recency_days: number; frequency: number; monetary: number;
  r: number; f: number; m: number; segment: string;
};
type Rfm = {
  currency: string; from: string; to: string;
  segments: { segment: string; customers: number; monetary: number }[]; customers: RfmCustomer[]; sql: string;
};
type Cohorts = {
  currency: string; dataFrom: string;
  cohorts: { cohort: string; size: number; retention: { offset: number; customers: number }[] }[]; sql: string;
};
type Snapshots = {
  currency: string; sql: string;
  items: { snapshot_date: string; backlog_total: number; backlog_count: number; backlog_blocked: number;
    orders_30d: number; total_30d: number; active_customers_30d: number }[];
};

const TABS = ["Trend", "ABC-Analyse", "RFM", "Kohorten", "Verlauf"] as const;
type Tab = (typeof TABS)[number];

const date = (iso: string) => new Date(iso).toLocaleDateString("de-DE");
const monthLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("de-DE", { month: "short", year: "2-digit" });
const mio = (n: number) => `${(n / 1e6).toLocaleString("de-DE", { maximumFractionDigits: 1 })} Mio.`;
const pct = (n: number | null) =>
  n === null ? "–" : `${n.toLocaleString("de-DE", { maximumFractionDigits: 1 })} %`;

export function SqlBox({ sql }: { sql: string }) {
  return (
    <details className="sql">
      <summary>SQL anzeigen</summary>
      <pre>{sql}</pre>
    </details>
  );
}

export function Loading<T>({ state, children }: {
  state: { data?: T; error?: string; loading: boolean }; children: (data: T) => React.ReactNode;
}) {
  if (state.loading) return <p className="status">Lädt...</p>;
  if (state.error) return <p className="status error">Fehler: {state.error}</p>;
  return state.data ? <>{children(state.data)}</> : null;
}

function TrendTab() {
  const state = useFetch<Trend>("/analytics/trend");
  return (
    <Loading state={state}>
      {(d) => (
        <>
          <p className="hint">
            Auftragseingang pro Monat mit gleitendem 3-Monats-Durchschnitt (<code>AVG() OVER</code>) und
            Vorjahresmonat (<code>LAG(…, 12)</code>). Der laufende Monat ist unvollständig und wird nicht verglichen.
          </p>
          <div className="chart-box tall">
            <ResponsiveContainer>
              <ComposedChart data={d.months.map((m) => ({ ...m, label: monthLabel(m.month) }))}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="label" fontSize={12} />
                <YAxis tickFormatter={(v: number) => mio(v)} fontSize={12} width={70} />
                <Tooltip formatter={(v) => money(Number(v), d.currency)} />
                <Legend />
                <Bar dataKey="revenue" name="Auftragseingang" fill="#0a6ed1" />
                <Line dataKey="moving_avg_3m" name="Ø 3 Monate" stroke="#f79009" dot={false} strokeWidth={2} />
                <Line dataKey="revenue_prev_year" name="Vorjahr" stroke="#98a2b3" dot={false} strokeDasharray="5 4" />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <table className="compact">
            <thead>
              <tr><th>Monat</th><th>Auftragseingang</th><th>Aufträge</th><th>ggü. Vorjahr</th><th>Marge</th></tr>
            </thead>
            <tbody>
              {[...d.months].reverse().slice(0, 13).map((m) => (
                <tr key={m.month}>
                  <td>{monthLabel(m.month)}{m.partial && <span className="hint"> (läuft)</span>}</td>
                  <td>{money(m.revenue, d.currency)}</td>
                  <td>{fmt(m.orders)}</td>
                  <td className={m.yoy_pct === null ? "" : m.yoy_pct >= 0 ? "delta good" : "delta bad"}>
                    {m.yoy_pct === null ? "–" : `${m.yoy_pct > 0 ? "▲" : "▼"} ${pct(Math.abs(m.yoy_pct))}`}
                  </td>
                  <td>{pct(m.margin_pct)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <SqlBox sql={d.sql} />
        </>
      )}
    </Loading>
  );
}

function AbcTab() {
  const [dimension, setDimension] = useState<"customer" | "product">("customer");
  const state = useFetch<Abc>(`/analytics/abc?dimension=${dimension}&months=12`);
  return (
    <>
      <div className="presets">
        <button className={dimension === "customer" ? "active" : ""} onClick={() => setDimension("customer")}>Kunden</button>
        <button className={dimension === "product" ? "active" : ""} onClick={() => setDimension("product")}>Produkte</button>
      </div>
      <Loading state={state}>
        {(d) => (
          <>
            <p className="hint">
              Letzte 12 Monate ({date(d.from)} – {date(d.to)}). Sortiert nach Umsatz, kumulierter Anteil per
              Fensterfunktion (<code>SUM() OVER</code>): A = bis 80 %, B = bis 95 %, C = Rest.
            </p>
            <div className="kpis abc">
              {(["A", "B", "C"] as const).map((k) => {
                const total = d.summary.A.revenue + d.summary.B.revenue + d.summary.C.revenue;
                return (
                  <div className="kpi" key={k}>
                    <span className="label">Klasse {k}</span>
                    <strong>{fmt(d.summary[k].count)} {dimension === "customer" ? "Kunden" : "Produkte"}</strong>
                    <span className="hint">{pct(total ? (d.summary[k].revenue / total) * 100 : 0)} des Umsatzes</span>
                  </div>
                );
              })}
            </div>
            <table className="compact">
              <thead>
                <tr>
                  <th>#</th><th>{dimension === "customer" ? "Kunde" : "Produkt"}</th><th>Umsatz</th><th>Anteil</th>
                  <th>Kumuliert</th>{dimension === "product" && <th>Marge</th>}<th>Klasse</th>
                </tr>
              </thead>
              <tbody>
                {d.items.map((r) => (
                  <tr key={r.key}>
                    <td>{r.rank}</td>
                    <td>{r.label} <span className="hint">{r.key}</span></td>
                    <td>{money(r.revenue, d.currency)}</td>
                    <td>{pct(r.share)}</td>
                    <td>{pct(r.cum_share)}</td>
                    {dimension === "product" && <td>{pct(r.margin_pct)}</td>}
                    <td><span className={`badge abc-${r.class}`}>{r.class}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <SqlBox sql={d.sql} />
          </>
        )}
      </Loading>
    </>
  );
}

function RfmTab() {
  const state = useFetch<Rfm>("/analytics/rfm?months=12");
  return (
    <Loading state={state}>
      {(d) => (
        <>
          <p className="hint">
            Letzte 12 Monate. R = Tage seit der letzten Bestellung (feste Schwellen), F = Anzahl Aufträge und
            M = Umsatz jeweils in Quintilen (<code>NTILE(5)</code>, 5 = beste). Daraus ergibt sich das Segment.
          </p>
          <div className="segments">
            {d.segments.map((s) => (
              <div className={`kpi seg-${s.segment.replace(/\W/g, "")}`} key={s.segment}>
                <span className="label">{s.segment}</span>
                <strong>{fmt(s.customers)}</strong>
                <span className="hint">{mio(s.monetary)} {d.currency}</span>
              </div>
            ))}
          </div>
          <table className="compact">
            <thead>
              <tr><th>Kunde</th><th>Letzte Bestellung</th><th>Aufträge</th><th>Umsatz</th><th>R-F-M</th><th>Segment</th></tr>
            </thead>
            <tbody>
              {d.customers.map((c) => (
                <tr key={c.customer}>
                  <td>{c.name} <span className="hint">{c.customer}</span></td>
                  <td>{date(c.last_order)} <span className="hint">(vor {fmt(c.recency_days)} T.)</span></td>
                  <td>{fmt(c.frequency)}</td>
                  <td>{money(c.monetary, d.currency)}</td>
                  <td>{c.r}-{c.f}-{c.m}</td>
                  <td><span className="badge">{c.segment}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
          <SqlBox sql={d.sql} />
        </>
      )}
    </Loading>
  );
}

function CohortTab() {
  const state = useFetch<Cohorts>("/analytics/cohorts");
  return (
    <Loading state={state}>
      {(d) => {
        const maxOffset = Math.max(0, ...d.cohorts.flatMap((c) => c.retention.map((r) => r.offset)));
        return (
          <>
            <p className="hint">
              Kohorte = Monat der ersten Bestellung. Jede Zelle zeigt, wie viel Prozent der Kohorte im Monat
              N danach wieder bestellt hat (<code>date_trunc</code> + Join). Kunden, die schon im ersten Datenmonat
              ({monthLabel(d.dataFrom)}) bestellt haben, sind Bestandskunden und zählen nicht als Kohorte.
            </p>
            {d.cohorts.length === 0 ? (
              <p className="status">Im Datenzeitraum sind keine neuen Kunden hinzugekommen.</p>
            ) : (
              <div className="cohort-wrap">
                <table className="cohorts">
                  <thead>
                    <tr>
                      <th>Kohorte</th><th>Kunden</th>
                      {Array.from({ length: maxOffset + 1 }, (_, i) => <th key={i}>M{i}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {d.cohorts.map((c) => {
                      const byOffset = new Map(c.retention.map((r) => [r.offset, r.customers]));
                      return (
                        <tr key={c.cohort}>
                          <td>{monthLabel(c.cohort)}</td>
                          <td>{c.size}</td>
                          {Array.from({ length: maxOffset + 1 }, (_, i) => {
                            const n = byOffset.get(i);
                            const share = n && c.size ? (n / c.size) * 100 : 0;
                            return (
                              <td key={i} style={{ background: share ? `rgba(10, 110, 209, ${0.12 + share / 130})` : undefined,
                                color: share > 60 ? "#fff" : undefined }}>
                                {n ? `${Math.round(share)} %` : ""}
                              </td>
                            );
                          })}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <SqlBox sql={d.sql} />
          </>
        );
      }}
    </Loading>
  );
}

function SnapshotTab() {
  const state = useFetch<Snapshots>("/analytics/snapshots");
  return (
    <Loading state={state}>
      {(d) => (
        <>
          <p className="hint">
            Der Sync speichert jeden Tag eine Momentaufnahme. So entsteht ein Verlauf für Werte, die SAP nicht
            historisch liefert, z. B. den Auftragsbestand (offene Aufträge der letzten 90 Tage).
          </p>
          {d.items.length < 2 ? (
            <p className="status">
              Bisher {d.items.length} Momentaufnahme{d.items.length === 1 ? "" : "n"} – der Verlauf füllt sich mit jedem Tag.
            </p>
          ) : (
            <div className="chart-box">
              <ResponsiveContainer>
                <LineChart data={d.items.map((s) => ({ ...s, label: date(s.snapshot_date) }))}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="label" fontSize={12} />
                  <YAxis tickFormatter={(v: number) => mio(v)} fontSize={12} width={70} />
                  <Tooltip formatter={(v) => money(Number(v), d.currency)} />
                  <Legend />
                  <Line dataKey="backlog_total" name="Auftragsbestand" stroke="#0a6ed1" strokeWidth={2} />
                  <Line dataKey="total_30d" name="Auftragseingang 30 Tage" stroke="#f79009" strokeWidth={2} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
          <table className="compact">
            <thead>
              <tr><th>Datum</th><th>Auftragsbestand</th><th>Offene Aufträge</th><th>Liefersperren</th><th>Eingang 30 Tage</th><th>Aktive Kunden</th></tr>
            </thead>
            <tbody>
              {[...d.items].reverse().map((s) => (
                <tr key={s.snapshot_date}>
                  <td>{date(s.snapshot_date)}</td>
                  <td>{money(s.backlog_total, d.currency)}</td>
                  <td>{fmt(s.backlog_count)}</td>
                  <td>{fmt(s.backlog_blocked)}</td>
                  <td>{money(s.total_30d, d.currency)}</td>
                  <td>{fmt(s.active_customers_30d)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <SqlBox sql={d.sql} />
        </>
      )}
    </Loading>
  );
}

export default function Analytics() {
  const [tab, setTab] = useState<Tab>("Trend");
  const status = useFetch<Status>("/analytics/status");
  const s = status.data;
  return (
    <section className="card">
      <h2>Analysen (SQL)</h2>
      {status.error && <p className="status error">Fehler: {status.error}</p>}
      {s && (
        <p className="hint">
          Datenbasis PostgreSQL: {fmt(s.orders)} Aufträge, {fmt(s.items)} Positionen, {fmt(s.customers)} Kunden
          {s.data_from && s.data_to && <> ({date(s.data_from)} – {date(s.data_to)})</>}
          {s.last_ok && <> · letzter Sync {new Date(s.last_ok.finished_at).toLocaleString("de-DE")}</>}
        </p>
      )}
      <div className="tabs">
        {TABS.map((t) => (
          <button key={t} className={t === tab ? "active" : ""} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      {tab === "Trend" && <TrendTab />}
      {tab === "ABC-Analyse" && <AbcTab />}
      {tab === "RFM" && <RfmTab />}
      {tab === "Kohorten" && <CohortTab />}
      {tab === "Verlauf" && <SnapshotTab />}
    </section>
  );
}
