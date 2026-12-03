// Prozesse aus der Praxis: Bedarfsplanung im Einkauf und automatische Anzahlungsrechnungen
import { useState } from "react";
import { API, fmt, money, useFetch } from "./api";
import { Loading, SqlBox } from "./Analytics";

type MrpRow = {
  level: 1 | 2; material: string; text: string; unit: string; procurement: "Fertigung" | "Einkauf";
  gross: number; stock: number; open_po: number; net: number; coverage_days: number | null;
  status: "Fehlmenge" | "Knapp" | "OK" | "Überbestand";
};
type Mrp = {
  plant: string; to: string; days: number; tightDays: number; excessDays: number;
  master: { boms: number; stock: number; purchase_items: number };
  summary: Record<MrpRow["status"], number>; production: MrpRow[]; purchasing: MrpRow[]; sql: string;
};
type Invoice = {
  invoiceNo: string; salesOrder: string; customerId: string; customerName: string; orderDate: string;
  orderAmount: number; ratePct: number; amount: number; currency: string; dueDate: string;
  createdAt: string; sentAt: string | null; sentTo: string | null; pdfPath: string;
};
type Candidates = {
  minAmount: number; from: string; to: string; sql: string;
  items: { sales_order: string; customer_id: string; customer_name: string; order_date: string;
    order_amount: number; currency: string }[];
};

const TABS = ["Bedarfsplanung", "Anzahlungsrechnungen"] as const;
type Tab = (typeof TABS)[number];
const date = (iso: string) => new Date(iso).toLocaleDateString("de-DE");
const STATUS_CLASS: Record<MrpRow["status"], string> = {
  Fehlmenge: "st-short", Knapp: "st-tight", OK: "st-ok", "Überbestand": "st-excess",
};

function MrpTable({ rows, onlyCritical }: { rows: MrpRow[]; onlyCritical: boolean }) {
  const shown = onlyCritical ? rows.filter((r) => r.status === "Fehlmenge" || r.status === "Knapp") : rows;
  if (!shown.length) return <p className="hint">Keine kritischen Materialien.</p>;
  return (
    <div className="table-scroll"><table className="compact">
      <thead>
        <tr>
          <th>Stufe</th><th>Material</th><th>Bezeichnung</th><th className="num">Bruttobedarf</th>
          <th className="num">Bestand</th><th className="num">Bestellt</th><th className="num">Nettobedarf</th>
          <th className="num">Reichweite</th><th>Status</th>
        </tr>
      </thead>
      <tbody>
        {shown.map((r) => (
          <tr key={`${r.level}-${r.material}`}>
            <td>{r.level === 1 ? "Erzeugnis" : "Komponente"}</td>
            <td>{r.material}</td><td>{r.text}</td>
            <td className="num">{fmt(r.gross)}</td><td className="num">{fmt(r.stock)}</td>
            <td className="num">{fmt(r.open_po)}</td>
            <td className="num"><strong>{r.net > 0 ? `${fmt(r.net)} ${r.unit}` : "–"}</strong></td>
            <td className="num">{r.coverage_days === null ? "–" : `${fmt(r.coverage_days)} Tage`}</td>
            <td><span className={`badge ${STATUS_CLASS[r.status]}`}>{r.status}</span></td>
          </tr>
        ))}
      </tbody>
    </table></div>
  );
}

function MrpTab() {
  const [days, setDays] = useState(90);
  const [onlyCritical, setOnlyCritical] = useState(false);
  const state = useFetch<Mrp>(`/purchasing/mrp?days=${days}`);
  return (
    <>
      <div className="toolbar">
        <label>
          Bedarf aus offenen Aufträgen der letzten{" "}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[30, 60, 90, 180].map((d) => <option key={d} value={d}>{d} Tage</option>)}
          </select>
        </label>
        <label>
          <input type="checkbox" checked={onlyCritical} onChange={(e) => setOnlyCritical(e.target.checked)} />{" "}
          nur Fehlmengen und knappe Materialien
        </label>
      </div>
      <Loading state={state}>
        {(d) => (
          <>
            <p className="hint">
              Werk {d.plant}: Bruttobedarf (offene Kundenaufträge) − Lagerbestand − offene Bestellungen = Nettobedarf.
              Fertigerzeugnisse werden über die Stückliste in Komponenten aufgelöst (2 Stufen). Reichweite = (Bestand +
              Bestellt) / Tagesverbrauch der letzten 90 Tage; knapp unter {d.tightDays}, Überbestand über{" "}
              {d.excessDays} Tagen. Stammdaten: {fmt(d.master.boms)} Stücklisten, {fmt(d.master.stock)} Bestände,{" "}
              {fmt(d.master.purchase_items)} offene Bestellpositionen.
            </p>
            <div className="kpis abc mrp">
              {(Object.keys(STATUS_CLASS) as MrpRow["status"][]).map((s) => (
                <div key={s} className={`kpi ${STATUS_CLASS[s]}`}><span className="label">{s}</span><strong>{fmt(d.summary[s])}</strong></div>
              ))}
            </div>
            <h3>Fertigung (Planaufträge)</h3>
            <MrpTable rows={d.production} onlyCritical={onlyCritical} />
            <h3>Einkauf (Bestellvorschläge)</h3>
            <MrpTable rows={d.purchasing} onlyCritical={onlyCritical} />
            <SqlBox sql={d.sql} />
          </>
        )}
      </Loading>
    </>
  );
}

function DownPaymentTab() {
  const invoices = useFetch<{ items: Invoice[] }>("/down-payments");
  const candidates = useFetch<Candidates>("/down-payments/candidates");
  return (
    <>
      <p className="hint">
        n8n ruft täglich <code>POST /api/down-payments/run</code> auf (geschützt mit Token): Für jeden neuen Großauftrag
        wird genau eine Anzahlungsrechnung (30 %) als PDF erzeugt und per E-Mail versendet. Die SAP-Sandbox ist
        schreibgeschützt, daher werden die Rechnungen in PostgreSQL geführt.
      </p>
      <h3>Versendete und offene Anzahlungsrechnungen</h3>
      <Loading state={invoices}>
        {(d) => d.items.length === 0 ? <p className="hint">Noch keine Anzahlungsrechnungen erzeugt.</p> : (
          <div className="table-scroll"><table className="compact">
            <thead>
              <tr>
                <th>Rechnung</th><th>Auftrag</th><th>Kunde</th><th className="num">Auftragswert</th>
                <th className="num">Anzahlung</th><th>Fällig</th><th>Versand</th><th>PDF</th>
              </tr>
            </thead>
            <tbody>
              {d.items.map((i) => (
                <tr key={i.invoiceNo}>
                  <td>{i.invoiceNo}</td><td>{i.salesOrder}</td><td>{i.customerName}</td>
                  <td className="num">{money(i.orderAmount, i.currency)}</td>
                  <td className="num"><strong>{money(i.amount, i.currency)}</strong> ({i.ratePct} %)</td>
                  <td>{date(i.dueDate)}</td>
                  <td>{i.sentAt ? <span className="badge st-ok">{date(i.sentAt)}</span>
                    : <span className="badge st-tight">offen</span>}</td>
                  <td><a href={`${API}${i.pdfPath.replace(/^\/api/, "")}`} target="_blank" rel="noreferrer">öffnen</a></td>
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Loading>
      <h3>Kandidaten für den nächsten Lauf</h3>
      <Loading state={candidates}>
        {(d) => (
          <>
            <p className="hint">
              Offene Aufträge ab {fmt(d.minAmount)} vom {date(d.from)} bis {date(d.to)} ohne Anzahlungsrechnung.
            </p>
            {d.items.length === 0 ? <p className="hint">Keine Kandidaten.</p> : (
              <div className="table-scroll"><table className="compact">
                <thead><tr><th>Auftrag</th><th>Datum</th><th>Kunde</th><th className="num">Auftragswert</th></tr></thead>
                <tbody>
                  {d.items.map((c) => (
                    <tr key={c.sales_order}>
                      <td>{c.sales_order}</td><td>{date(c.order_date)}</td><td>{c.customer_name}</td>
                      <td className="num">{money(c.order_amount, c.currency)}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            )}
            <SqlBox sql={d.sql} />
          </>
        )}
      </Loading>
    </>
  );
}

export default function Operations() {
  const [tab, setTab] = useState<Tab>("Bedarfsplanung");
  return (
    <section className="card">
      <h2>Einkauf &amp; Auftragsabwicklung</h2>
      <div className="tabs">
        {TABS.map((t) => (
          <button key={t} className={t === tab ? "active" : ""} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      {tab === "Bedarfsplanung" && <MrpTab />}
      {tab === "Anzahlungsrechnungen" && <DownPaymentTab />}
    </section>
  );
}
