"""PDF-Dokumente: Anzahlungsrechnung und Montageunterlagen (fpdf2).

Die SAP-Sandbox erlaubt kein Anlegen von Belegen. Die Dokumente werden deshalb von der App
erzeugt und sind als Demo gekennzeichnet. In einem echten System käme die Anzahlungsanforderung
(Fakturaart FAZ) aus SAP und das PDF über die Ausgabesteuerung.
"""
from datetime import date

from fpdf import FPDF

COMPANY = "Demo Bike Manufacturing GmbH"
COMPANY_LINE = f"{COMPANY} - Musterstraße 1 - 12345 Musterstadt"


def _t(value) -> str:
    """Text für die PDF-Standardschrift (Latin-1); nicht darstellbare Zeichen ersetzen."""
    text = str(value if value is not None else "")
    text = text.replace("–", "-").replace("—", "-").replace("€", "EUR").replace("„", '"').replace("“", '"')
    return text.encode("latin-1", "replace").decode("latin-1")


def money(amount: float, currency: str) -> str:
    s = f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} {currency}"


def qty(value: float) -> str:
    s = f"{value:,.3f}".rstrip("0").rstrip(".") if value % 1 else f"{value:,.0f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def day(d: date) -> str:
    return d.strftime("%d.%m.%Y")


class _Doc(FPDF):
    def __init__(self, title: str):
        super().__init__(format="A4")
        self.doc_title = title
        self.set_auto_page_break(True, margin=22)
        self.set_margins(20, 18, 20)
        self.add_page()

    def header(self):
        self.set_font("Helvetica", "B", 13)
        self.cell(0, 7, _t(COMPANY), new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 8)
        self.set_text_color(110)
        self.cell(0, 5, _t("Demo-Dokument aus dem Portfolio-Projekt SAP Business Partners - kein echter Beleg"),
                  new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0)
        self.ln(4)

    def footer(self):
        self.set_y(-15)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(110)
        self.cell(0, 5, _t(f"{self.doc_title} - Seite {self.page_no()}/{{nb}}"), align="C")

    def address_block(self, name: str, address: dict | None):
        self.set_font("Helvetica", "", 7)
        self.set_text_color(110)
        self.cell(0, 4, _t(COMPANY_LINE), new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0)
        self.set_font("Helvetica", "", 10)
        lines = [name]
        if address:
            lines += [address.get("street", ""), f"{address.get('postalCode', '')} {address.get('city', '')}".strip(),
                      address.get("country", "")]
        for line in filter(None, lines):
            self.cell(0, 5, _t(line), new_x="LMARGIN", new_y="NEXT")
        self.ln(6)

    def facts(self, rows: list[tuple[str, str]]):
        """Zweispaltige Angaben rechtsbündig (Rechnungsnummer, Datum, ...)."""
        self.set_font("Helvetica", "", 9)
        for label, value in rows:
            self.set_x(105)
            self.cell(28, 5, _t(label))
            self.set_font("Helvetica", "B", 9)
            self.cell(0, 5, _t(value), new_x="LMARGIN", new_y="NEXT")
            self.set_font("Helvetica", "", 9)
        self.ln(4)

    def heading(self, text: str, size: int = 14):
        self.set_font("Helvetica", "B", size)
        self.cell(0, 8, _t(text), new_x="LMARGIN", new_y="NEXT")
        self.ln(1)

    def table(self, head: list[str], rows: list[list[str]], widths: list[float], align: str):
        self.set_font("Helvetica", "B", 8.5)
        self.set_fill_color(235, 240, 247)
        for h, w, a in zip(head, widths, align):
            self.cell(w, 7, _t(h), border="B", fill=True, align=a)
        self.ln()
        self.set_font("Helvetica", "", 8.5)
        for row in rows:
            if self.get_y() > 265:
                self.add_page()
            for v, w, a in zip(row, widths, align):
                self.cell(w, 6, _t(v), border="B", align=a)
            self.ln()
        self.ln(3)


def down_payment_invoice(inv: dict, address: dict | None) -> bytes:
    """Anzahlungsrechnung zu einem Kundenauftrag."""
    pdf = _Doc(f"Anzahlungsrechnung {inv['invoice_no']}")
    pdf.alias_nb_pages()
    pdf.address_block(inv["customer_name"], address)
    pdf.facts([
        ("Rechnungsnr.", inv["invoice_no"]),
        ("Datum", day(inv["created_at"].date() if hasattr(inv["created_at"], "date") else inv["created_at"])),
        ("Kundennr.", inv["customer_id"]),
        ("Auftrag", f"{inv['sales_order']} vom {day(inv['order_date'])}"),
    ])
    pdf.heading("Anzahlungsrechnung")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(0, 5, _t(
        f"Sehr geehrte Damen und Herren,\n\nvielen Dank für Ihren Auftrag {inv['sales_order']}. "
        f"Gemäß den vereinbarten Zahlungsbedingungen stellen wir Ihnen eine Anzahlung von "
        f"{qty(float(inv['rate_pct']))} % des Auftragswerts in Rechnung."))
    pdf.ln(4)
    order_amount, amount = float(inv["order_amount"]), float(inv["amount"])
    pdf.table(["Beschreibung", "Betrag"],
              [[f"Auftragswert (netto), Auftrag {inv['sales_order']}", money(order_amount, inv["currency"])],
               [f"Anzahlung {qty(float(inv['rate_pct']))} %", money(amount, inv["currency"])]],
              [120, 50], "LR")
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(120, 8, _t("Zu zahlender Betrag"))
    pdf.cell(50, 8, _t(money(amount, inv["currency"])), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("Helvetica", "", 9.5)
    pdf.multi_cell(0, 5, _t(
        f"Bitte überweisen Sie den Betrag bis zum {day(inv['due_date'])} unter Angabe der Rechnungsnummer "
        f"{inv['invoice_no']}. Die Anzahlung wird mit der Schlussrechnung verrechnet.\n\n"
        "Hinweis: Umsatzsteuer und Bankverbindung sind in diesem Demo-Dokument vereinfacht bzw. weggelassen."))
    return bytes(pdf.output())


def assembly_documents(order: dict, address: dict | None, positions: list[dict]) -> bytes:
    """Montageunterlagen: Positionen mit Stücklistenauflösung und Materialverfügbarkeit."""
    pdf = _Doc(f"Montageunterlagen Auftrag {order['id']}")
    pdf.alias_nb_pages()
    pdf.heading(f"Montageunterlagen - Auftrag {order['id']}", 15)
    pdf.facts([
        ("Kunde", f"{order['customerName']} ({order['customer']})"),
        ("Auftragsdatum", day(order["date"])),
        ("Wunschtermin", day(order["requestedDate"]) if order.get("requestedDate") else "-"),
        ("Werk", order["plant"]),
        ("Erstellt am", day(date.today())),
    ])
    if address:
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(0, 5, _t("Lieferadresse: " + ", ".join(filter(None, [
            address.get("street"), f"{address.get('postalCode', '')} {address.get('city', '')}".strip(),
            address.get("country")]))))
        pdf.ln(3)

    shortages = 0
    for p in positions:
        pdf.heading(f"Pos. {p['item']}: {p['text'] or p['material']} ({p['material']}) - {qty(p['quantity'])} {p['unit']}",
                    11)
        if not p["components"]:
            pdf.set_font("Helvetica", "I", 9)
            pdf.cell(0, 6, _t("Keine Stückliste (Handelsware): direkt aus dem Lager kommissionieren."),
                     new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)
            continue
        rows = []
        for c in p["components"]:
            ok = c["stock"] >= c["required"]
            shortages += not ok
            rows.append([c["component"], c["description"], f"{qty(c['required'])} {c['unit']}",
                         f"{qty(c['stock'])}", "ok" if ok else f"FEHLT {qty(c['required'] - c['stock'])}", "[  ]"])
        pdf.table(["Komponente", "Bezeichnung", "Bedarf", "Bestand", "Verfügbar", "Bereit"],
                  rows, [34, 58, 24, 22, 22, 10], "LLRRLC")

    pdf.heading("Arbeitsschritte", 11)
    pdf.set_font("Helvetica", "", 9.5)
    for step in ["Material laut Stückliste bereitstellen", "Montage", "Funktions- und Qualitätsprüfung",
                 "Verpackung und Versandvorbereitung"]:
        pdf.cell(8, 7, "[  ]")
        pdf.cell(90, 7, _t(step))
        pdf.cell(0, 7, _t("Datum/Kürzel: ____________"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    pdf.set_font("Helvetica", "B" if shortages else "", 9.5)
    pdf.multi_cell(0, 5, _t(f"Achtung: {shortages} Komponente(n) nicht ausreichend am Lager - Einkauf informieren."
                            if shortages else "Alle Komponenten sind laut Bestand verfügbar."))
    return bytes(pdf.output())
