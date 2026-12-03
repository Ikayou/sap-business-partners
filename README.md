# SAP Business Partners Dashboard

Kleines Portfolio-Projekt: Eine React-Oberfläche zeigt Geschäftspartner und Aufträge aus der **SAP API Business Hub Sandbox** (S/4HANA Cloud, OData v2). Ein FastAPI-Backend kapselt den API-Key und bereitet die Daten auf.

![Screenshot](docs/screenshot.png)

## Funktionen

- **Geschäftspartner-Suche** (`API_BUSINESS_PARTNER`): Es wird erst etwas angezeigt, wenn ein Name oder eine Nummer eingegeben wird (Suche auf dem SAP-Server, max. 50 Treffer, Hinweis „50 von 292 Treffern – bitte Suche verfeinern“)
- **Ladeanzeige** („Lädt...“) und Fehlermeldungen (SAP-Fehler werden mit der Original-Meldung angezeigt)
- **Detailansicht** per Klick auf einen Partner: Adresse und E-Mail-Adresse(n)
- **Auftragsübersicht** (`API_SALES_ORDER_SRV`) mit Paging, Filtern und Positionen
- **Auswertung** mit Recharts (Nettowert pro Tag/Monat, Top-8-Kunden mit Namen)
- **Kennzahlen mit Vorperiodenvergleich**: Nettowert, Anzahl, Ø Auftragswert und Aufträge mit Liefersperre, jeweils im Vergleich zum gleich langen Zeitraum davor
- **Umsatz nach Produkt**: Top 10 Materialien aus den Auftragspositionen (`A_SalesOrderItem`)
- **Währungsfilter**: Aufträge und Auswertungen je Währung (USD, EUR, AUD, ...)
- **CSV-Export** der gefilterten Auftragsliste (Excel-tauglich)
- **Verknüpfte Bereiche**: Partner, Aufträge und Auswertung hängen zusammen (siehe unten)
- **SQL-Analysen mit PostgreSQL**: nächtlicher Sync der SAP-Aufträge in eine eigene Datenbank; Trend mit Vorjahr, ABC-, RFM- und Kohortenanalyse, täglicher Verlauf des Auftragsbestands (siehe [unten](#sql-analysen-postgresql))
- **Automatischer Tagesbericht mit n8n**: KI-Zusammenfassung der Kennzahlen jeden Morgen per Telegram, die automatische Auswertung für die Geschäftsführung (siehe [unten](#automatischer-tagesbericht-n8n))
- **Einkauf & Auftragsabwicklung** (siehe [unten](#einkauf--auftragsabwicklung)):
  - **Materialbedarfsplanung im Einkauf**: Netto-Bedarf aus offenen Aufträgen, Bestand und Bestellungen, zweistufige Stücklistenauflösung, Reichweite und Status
  - **Automatischer Versand von Anzahlungsrechnungen**: n8n erzeugt für neue Großaufträge eine Anzahlungsrechnung als PDF und verschickt sie per E-Mail
  - **Unterlagen für die Montageplanung**: PDF je Auftrag mit Stückliste, Materialverfügbarkeit und Checkliste

### Verknüpfung der Bereiche

Aufträge enthalten nur die Kundennummer (`SoldToParty`). Diese ist **identisch mit der Nummer des Geschäftspartners** (`BusinessPartner`). Darüber sind die drei Bereiche verbunden:

| Aktion | Wirkung |
|---|---|
| Partner auswählen → „Aufträge dieses Partners anzeigen“ | Auftragsübersicht und Auswertung werden auf diesen Kunden gefiltert (Filter-Chip mit ✕) |
| Auftrag anklicken | Positionen **und** Kundendaten (Adresse, E-Mail) des Auftrags; Button „Aufträge dieses Partners anzeigen“ |
| Balken im Diagramm anklicken | Auftragsübersicht und Auswertung werden auf diesen Kunden gefiltert |
| Filter ändern (Zeitraum, Status, Währung, Kundenname) | Auftragsübersicht, Auswertung, Produktumsatz **und** CSV-Export nutzen dieselben Filter, also dieselben Aufträge |

Technisch teilen sich die Bereiche einen gemeinsamen Filter-Zustand in `App.tsx`; im Backend bündelt die Klasse `OrderQuery` die Filter für Liste, Auswertung, Produkte und Export.

![Auswertung](docs/screenshot-charts.png)

### Kennzahlen mit Vorperiodenvergleich

- Vier Kennzahlen für den gewählten Zeitraum: **Nettowert**, **Anzahl Aufträge**, **Ø Auftragswert**, **Aufträge mit Liefersperre**
- Verglichen wird mit dem **gleich langen Zeitraum direkt davor** (z. B. 26.10.–24.11. gegen 26.09.–25.10.), mit Veränderung in Prozent (▲/▼; bei Liefersperren ist „mehr“ rot)
- Schnellauswahl: Letzte 7 Tage, Letzte 30 Tage, Dieser Monat, Letzter Monat. Ohne Zeitraum gelten die letzten 30 Tage. Die Auswahl setzt die Datumsfilter und wirkt damit auch auf Liste, Auswertung und Export.
- Alle anderen Filter (Kunde, Status, Währung) gelten für beide Zeiträume; die Währung wird festgelegt, weil Beträge verschiedener Währungen nicht addierbar sind
- Enthält ein Zeitraum mehr als 5.000 Aufträge, beruhen Nettowert und Durchschnitt nur auf den neuesten 5.000 (Hinweis in der Oberfläche, kein Vergleich). Die Anzahlen sind immer exakt (`$inlinecount`).

### Umsatz nach Produkt, Währung und Export

![Umsatz nach Produkt](docs/screenshot-products.png)

- **Umsatz nach Produkt**: Die Positionen (`A_SalesOrderItem`) der passenden Aufträge werden nach Material zusammengefasst (Positionen, Menge, Nettowert, Anteil). Die Filter des Auftragskopfs (Kunde, Zeitraum, Status) wirken über die Navigation `to_SalesOrder/...` direkt auf dem SAP-Server. Mengen werden nur angezeigt, wenn alle Positionen dieselbe Einheit haben.
- **Währung**: Summen verschiedener Währungen sind nicht addierbar, und die Sandbox liefert keine Wechselkurse. Deshalb gibt es **keine Umrechnung**, sondern einen Währungsfilter (mit Anzahl je Währung). Bei „Alle“ nutzen Auswertung und Produkte die Währung des ersten Treffers und weisen auf übersprungene Datensätze hin.
- **CSV-Export**: Die aktuelle Auswahl (bis zu 5.000 Aufträge) als `auftraege_JJJJ-MM-TT.csv`. Trennzeichen `;`, Dezimalkomma und UTF-8 mit BOM, damit deutsches Excel die Datei und Umlaute korrekt öffnet. Textzellen, die mit `=`, `+`, `-` oder `@` beginnen, werden entschärft (Schutz vor CSV-/Formel-Injection).

### Geschäftspartner-Suche

![Geschäftspartner-Suche](docs/screenshot-partners.png)

### Auftragsübersicht (Beleg-Abfrage)

![Auftragsübersicht](docs/screenshot-orders.png)

- Kundenaufträge (neueste zuerst) mit Datum, Kunde, Nettowert und Status
- **Paging**: 20 Aufträge pro Seite mit Gesamtzahl („Seite 1 von 4 (72 Aufträge)“). Die Sandbox enthält über 500.000 Aufträge, daher wird nie alles auf einmal geladen (`$top`, `$skip`, `$inlinecount`).
- **Filter nach Zeitraum** (Von/Bis, inklusive), **nach Kundenname** (mit 0,4 s Verzögerung, damit nicht bei jedem Tastendruck SAP abgefragt wird) und **nach Status** (Offen / In Bearbeitung / Abgeschlossen). Bei jeder Filteränderung springt die Ansicht zurück auf Seite 1.
- Beide Filter laufen **auf dem SAP-Server** (`$filter`), nicht im Browser
- Markierung „Liefersperre“ bei Aufträgen mit Lieferblock
- Klick auf einen Auftrag zeigt die **Positionen** (Kopf → Position, `to_Item`) und den Link **„Montageunterlagen (PDF)“**

So funktioniert der Kundenname-Filter: Aufträge enthalten nur die Kundennummer (`SoldToParty`). Das Backend sucht zuerst die passenden Geschäftspartner über den Namen und filtert dann die Aufträge nach diesen Nummern. Die Namen der Treffer werden für die Anzeige wieder aufgelöst.

## Automatischer Tagesbericht (n8n)

Der n8n-Workflow [`n8n/sap-daily-summary.json`](n8n/sap-daily-summary.json) schickt der Geschäftsführung jeden Morgen einen Vertriebsbericht per Telegram. Er enthält den Auftragseingang der letzten 30 Tage, den Monat bis gestern im Vergleich zum Vormonat, den Auftragsbestand, Großaufträge, die Abhängigkeit von den größten Kunden, die Top-Produkte mit Marge, neue und inaktive Kunden sowie Kunden, deren RFM-Segment sich verschlechtert hat. Stichtag ist jeweils **gestern**, weil der laufende Tag morgens noch unvollständig ist. Am Ende steht eine kurze KI-Einschätzung.

Alle Zahlen kommen in **einer** Abfrage aus PostgreSQL (`/api/briefing`, ca. 0,1 s statt vorher ca. 4 s über OData). Ist der nächtliche Sync fehlgeschlagen oder veraltet, steht eine ⚠️-Warnung am Anfang des Berichts; ist das Backend nicht erreichbar, kommt statt des Berichts eine Fehlermeldung.

![n8n-Workflow](docs/screenshot-n8n-sap.png)

```
Jeden Tag 9:00 → Briefing holen → Bericht vorbereiten → OpenRouter Einschätzung → Nachricht bauen → Telegram senden
```

| Knoten | Aufgabe |
|---|---|
| **Jeden Tag 9:00** | Zeitplan-Trigger (Cron `0 9 * * *`) |
| **Briefing holen** | `GET /api/briefing?ref=<gestern>`: alle Kennzahlen aus PostgreSQL. Bei einem Fehler läuft der Workflow weiter („On Error: Continue“), damit die Fehlermeldung per Telegram ankommt |
| **Bericht vorbereiten** | Code-Knoten: baut den Bericht selbst (deutsche Zahlenformate, Mio.-Angaben, ▲/▼ mit 🟢/🔴, Anteile in %) und den Prompt für die Einschätzung |
| **OpenRouter Einschätzung** | `POST https://openrouter.ai/api/v1/chat/completions` (`google/gemini-2.5-flash-lite`): höchstens 3 Sätze mit wichtigster Veränderung, Risiko und Empfehlung |
| **Nachricht bauen** | Code-Knoten: hängt die Einschätzung an; fällt OpenRouter aus, wird der Bericht trotzdem verschickt |
| **Telegram senden** | Versand als HTML-Nachricht (fett, Emojis) |

Die Zahlen stammen direkt aus dem Code-Knoten und nicht aus dem KI-Modell. So kann sich das Modell nicht verrechnen; es liefert nur die Einschätzung.

| Abschnitt | Berechnung |
|---|---|
| **Monat bis Stichtag** | 1. des Monats bis gestern im Vergleich zu denselben Tagen im Vormonat (am Monatsersten: der erste Tag) |
| **Auftragsbestand** | Aufträge mit Status „Offen“ oder „In Bearbeitung“, die in den letzten 90 Tagen angelegt wurden (ältere offene Testaufträge der Sandbox werden ausgeblendet) |
| **Großaufträge** | Aufträge des Stichtags ab 100.000 (Schwelle im Knoten „Briefing holen“ über `large_from` änderbar) |
| **Abhängigkeit** | Anteil der drei größten Kunden am Auftragseingang der 30 Tage: unter 40 % 🟢 gering, ab 40 % 🟡 mittel, ab 60 % 🔴 hoch |
| **Neue Kunden** | bestellen in den letzten 30 Tagen, aber im Jahr davor nicht |
| **Inaktive Kunden** | haben in den 90 Tagen davor bestellt, in den letzten 30 Tagen aber nicht |
| **Segmentwechsel** | Vergleich der täglichen RFM-Segmente (`sap.rfm_snapshot`) mit dem Stand von vor 7 Tagen, z. B. „Top-Kunden → Gefährdet“ |
| **Warnungen** | letzter Sync fehlgeschlagen, kein erfolgreicher Sync seit 30 Stunden, Daten reichen nicht bis zum Stichtag |

Beispiel:

```
📊 SAP Tagesbericht · Stand 01.12.2026
Alle Beträge in USD

Auftragseingang 30 Tage (02.11.–01.12., Vergleich 03.10.–01.11.)
💰 Nettowert: 81,8 Mio. USD 🔴 ▼ 25,2 %
🧾 Aufträge: 2.294 🔴 ▼ 25,3 %
📦 Ø Auftragswert: 35.665 USD ➖ +0,2 %
⛔ Liefersperren: 0 (Vorperiode 0)

Monat bis Stichtag (01.12.–01.12. vs. 01.11.–01.11.)
📅 2,5 Mio. USD 🔴 ▼ 16,6 % · 78 Aufträge

Auftragsbestand (nicht abgeschlossen, angelegt seit 03.09.)
📋 211,0 Mio. USD in 5.699 Aufträgen (0 offen, 5.699 in Bearbeitung)

Großaufträge am 01.12. (ab 100.000 USD): 7
🔔 US Specialty Cycles 17 – 243.250 USD (Nr. 549787)
🔔 CA Specialty Cycles 2 – 201.550 USD (Nr. 549786)
   … (insgesamt 7; höchstens 5 werden aufgelistet)

Top-Kunden (30 Tage)
1. CA Specialty Cycles 4 – 6,6 Mio. USD (8,1 %)
2. US Specialty Cycles 3 – 6,2 Mio. USD (7,5 %)
3. CA Specialty Cycles 5 – 6,1 Mio. USD (7,5 %)
⚖️ Top 3 = 23,1 % des Auftragseingangs · Abhängigkeit 🟢 gering

Top-Produkte (30 Tage)
1. Racing Bike R300 – 20,6 Mio. USD (25,1 %, Marge 32,7 %)
2. M550 BIKE – 14,2 Mio. USD (17,3 %, Marge 44,2 %)
3. M525 BIKE – 10,8 Mio. USD (13,2 %, Marge 23,6 %)

Kunden
🆕 Neu (erste Bestellung seit über einem Jahr): keine
💤 Seit 30 Tagen ohne Bestellung: keine
📉 Verschlechtert seit 24.11. (RFM-Segment): 1
   • US Specialty Cycles 9: Top-Kunden → Gefährdet

💡 Einschätzung
(2–3 Sätze vom KI-Modell)
```

### Einrichten

1. In n8n **Workflows → Import from File** und `n8n/sap-daily-summary.json` auswählen.
2. In den drei Knoten „… holen“ die Backend-Adresse prüfen. Im Export steht `http://172.18.0.1:8001`: Das ist das Docker-Gateway, denn in einem n8n-Container ist `localhost` der Container selbst. Das Backend muss dafür auf Port 8001 und auf allen Schnittstellen laufen:
   ```bash
   uvicorn main:app --host 0.0.0.0 --port 8001
   ```
   Je nach Docker-Netz kann die Gateway-IP abweichen (`docker network inspect <netz>`); alternativ die IP des Rechners oder `http://host.docker.internal:8001` verwenden.
3. Zugangsdaten (Credentials) anlegen und zuweisen:
   - **OpenRouter**: „Bearer Auth“ mit dem API-Key von [openrouter.ai](https://openrouter.ai/)
   - **Telegram**: Bot-Token von `@BotFather`; im Knoten `HIER_CHAT_ID_EINTRAGEN` durch die eigene Chat-ID ersetzen
4. Mit **Test workflow** einmal manuell ausführen und danach den Workflow aktivieren.

Die Abfragen haben ein Timeout von 60 Sekunden, weil die Auswertungen bis zu 5.000 Aufträge aus der SAP-Sandbox laden.

## SQL-Analysen (PostgreSQL)

Die OData-API der Sandbox liefert höchstens 5.000 Zeilen pro Abfrage, kennt keine Gruppierung und begrenzt die Anfragen pro Sekunde. Deshalb werden die Aufträge zusätzlich in eine eigene **PostgreSQL**-Datenbank übernommen und dort mit SQL ausgewertet.

```
SAP OData ──(sync.py, nachts)──▶ PostgreSQL ──(SQL)──▶ FastAPI /api/analytics/* ──▶ React „Analysen (SQL)“
```

**Sync (ETL)** – [`backend/sync.py`](backend/sync.py)
- **Erstimport**: die letzten 24 Monate, monatsweise (Aufträge + Positionen). Ein abgebrochener Import wird beim nächsten Start fortgesetzt (`sap.initial_load`). Aktuell ca. 108.000 Aufträge in gut einer Minute.
- **Delta**: danach nur Aufträge, deren `LastChangeDateTime` nach dem letzten Stand liegt (mit einem Tag Sicherheitsabstand). Aufträge werden per `INSERT … ON CONFLICT DO UPDATE` aktualisiert, ihre Positionen ersetzt.
- **Kunden**: Namen neuer Auftraggeber aus `API_BUSINESS_PARTNER`.
- **Stammdaten für Werk 1710** (Materialien der Aufträge der letzten 120 Tage): Stücklisten (`API_BILL_OF_MATERIAL_SRV`), frei verwendbarer Bestand (`API_MATERIAL_STOCK_SRV`) und offene Bestellpositionen (`API_PURCHASEORDER_PROCESS_SRV`). Sie werden bei jedem Lauf vollständig ersetzt (ca. 20 Sekunden).
- **Momentaufnahme**: jeden Tag Auftragsbestand, Eingang der letzten 30 Tage und aktive Kunden in `sap.daily_snapshot` sowie das RFM-Segment jedes Kunden in `sap.rfm_snapshot` – Werte, die SAP nicht rückwirkend liefert.
- Jeder Lauf wird in `sap.sync_run` protokolliert (Dauer, Anzahl, Fehler).

**Datenmodell** – [`db/schema.sql`](db/schema.sql): `sap.customer`, `sap.sales_order`, `sap.sales_order_item` (inkl. `cost_amount` für die Marge), `sap.daily_snapshot`, `sap.rfm_snapshot`, `sap.sync_run`, `sap.initial_load`.

**Auswertungen** – [`backend/analytics.py`](backend/analytics.py); im Frontend lässt sich zu jeder Auswertung die SQL-Abfrage anzeigen.

| Auswertung | Frage | SQL-Technik |
|---|---|---|
| **Trend** | Wie entwickelt sich der Auftragseingang? Vorjahresvergleich, gleitender 3-Monats-Durchschnitt, Marge | `generate_series`, `LAG(…, 12) OVER`, `AVG() OVER (ROWS 2 PRECEDING)` |
| **ABC-Analyse** | Welche Kunden/Produkte machen 80 % des Umsatzes aus? (Produkte mit Marge) | `SUM() OVER (ORDER BY …)` (kumulierte Summe), `ROW_NUMBER()` |
| **RFM** | Welche Kunden sind Top-Kunden, welche gefährdet oder verloren? | CTEs, `NTILE(5)`, `CASE` |
| **Kohorten** | Wie viele Neukunden eines Monats bestellen in den Folgemonaten wieder? | `date_trunc`, Join der Kohorte mit den Aktivmonaten |
| **Verlauf** | Wie entwickelt sich der Auftragsbestand Tag für Tag? | tägliche `INSERT … ON CONFLICT` in `daily_snapshot` |

| Endpunkt | Beschreibung |
|---|---|
| `GET /api/analytics/status` | Datenumfang und letzter Sync |
| `GET /api/analytics/trend` | Monatsreihe mit Vorjahr, Ø 3 Monate und Marge |
| `GET /api/analytics/abc?dimension=customer\|product&months=12` | ABC-Klassen |
| `GET /api/analytics/rfm?months=12` | RFM-Werte und Segmente je Kunde |
| `GET /api/analytics/cohorts` | Kohorten-Matrix |
| `GET /api/analytics/snapshots` | Tägliche Momentaufnahmen |

Hinweise zu den Sandbox-Daten: Es gibt nur rund 60 Kunden, die meisten bestellen täglich. Deshalb gibt es kaum Kohorten (Neukunden), und Kunden, die schon im ersten Datenmonat bestellt haben, zählen als Bestandskunden. Der laufende Monat wird im Trend nicht mit dem Vorjahr verglichen.

## Einkauf & Auftragsabwicklung

Drei typische Prozesse eines Fertigungsunternehmens, umgesetzt auf den SAP-Daten. Die SAP-Sandbox ist schreibgeschützt: Belege (Anzahlungsrechnungen) werden deshalb von der App erzeugt und in PostgreSQL geführt. Alle PDFs sind als Demo gekennzeichnet.

### Materialbedarfsplanung im Einkauf

Bereich „Einkauf & Auftragsabwicklung → Bedarfsplanung“ (`GET /api/purchasing/mrp?days=90`), eine SQL-Abfrage mit mehreren CTEs:

1. **Bruttobedarf**: Mengen der offenen Kundenauftragspositionen (Status Offen/In Bearbeitung) im Planungshorizont
2. **Nettobedarf Stufe 1** = Bruttobedarf − Lagerbestand − offene Bestellungen (nicht unter 0). Erzeugnisse mit Stückliste → **Fertigung**, ohne Stückliste (Handelsware) → **Einkauf**
3. **Stufe 2**: Der Nettobedarf der Erzeugnisse wird über die Stückliste in Komponenten aufgelöst (Menge ÷ Basismenge) und erneut gegen Bestand und Bestellungen gerechnet → **Bestellvorschläge**
4. **Reichweite** = (Bestand + Bestellt) ÷ Tagesverbrauch der letzten 90 Tage; Status **Fehlmenge** / **Knapp** (< 30 Tage) / **OK** / **Überbestand** (> 365 Tage)

Vereinfachungen gegenüber SAP-MRP: keine Termine, Losgrößen, Sicherheitsbestände oder Wiederbeschaffungszeiten; als offene Bestellmenge zählt die Bestellmenge nicht vollständig gelieferter Positionen.

### Automatischer Versand von Anzahlungsrechnungen

```
n8n (werktags 9:15) ──POST /api/down-payments/run──▶ Backend: neue Großaufträge ≥ 200.000 ohne Anzahlungsrechnung
        │                                             → Rechnung AZ-JJJJ-NNNNN (30 %, fällig in 14 Tagen) in PostgreSQL
        ├── je Rechnung: GET /api/down-payments/{nr}.pdf   (PDF mit fpdf2, Adresse live aus SAP)
        ├── E-Mail (SMTP) mit PDF-Anhang
        └── POST /api/down-payments/{nr}/sent              (Versand wird protokolliert)
```

- **Idempotent**: Ein Auftrag bekommt nie zwei Anzahlungsrechnungen (`UNIQUE` auf `sales_order`, `ON CONFLICT DO NOTHING`), auch wenn der Workflow mehrfach läuft. Die Nummern kommen aus einer Sequenz.
- **Geschützt**: Schreibende Aufrufe brauchen den Header `X-Automation-Token` (Wert `AUTOMATION_TOKEN` aus `backend/.env`, Vergleich mit `secrets.compare_digest`). Ohne gesetzten Token sind sie gesperrt.
- Pro Lauf höchstens 5 Rechnungen (`limit`), damit ein Fehler nicht viele E-Mails auslöst. In der Demo geht die E-Mail an die eigene Adresse.
- Im Frontend (Tab „Anzahlungsrechnungen“) stehen die erzeugten Rechnungen mit Versandstatus und PDF sowie die Kandidaten für den nächsten Lauf.
- In einem echten System käme die Anzahlungsanforderung aus SAP (Fakturaart FAZ, in der Sandbox lesbar über `API_BILLING_DOCUMENT_SRV`) und das PDF aus der Ausgabesteuerung.

![Anzahlungsrechnung (PDF)](docs/screenshot-anzahlung.png)

Workflow einrichten: `n8n/sap-anzahlungsrechnungen.json` importieren, ein Credential **Header Auth** (Name `X-Automation-Token`, Wert = `AUTOMATION_TOKEN`) den Knoten „Rechnungen anlegen“ und „Als versendet markieren“ zuweisen, ein **SMTP**-Credential anlegen (Gmail: `smtp.gmail.com`, Port 465, SSL, App-Passwort), `HIER_EMAIL_EINTRAGEN` (Absender und Empfänger) ersetzen und den Workflow veröffentlichen (Publish).

### Unterlagen für die Montageplanung

`GET /api/assembly/{auftrag}.pdf` (Link „Montageunterlagen (PDF)“ in den Auftragspositionen): Auftragskopf, Positionen und Lieferadresse kommen live aus SAP, Stückliste und Bestand aus PostgreSQL. Je Position werden die Komponenten mit Bedarf, Bestand und Verfügbarkeit („ok“ / „FEHLT n“) aufgelistet, dazu eine Abhak-Spalte, die Arbeitsschritte (Bereitstellung, Montage, Prüfung, Versand) und ein Hinweis auf Fehlteile. Handelswaren ohne Stückliste werden direkt kommissioniert.

![Montageunterlagen (PDF)](docs/screenshot-montage.png)

| Endpunkt | Beschreibung |
|---|---|
| `GET /api/purchasing/mrp?days=90&tight_days=30&excess_days=365` | Bedarfsplanung (Fertigung / Einkauf) mit SQL |
| `GET /api/down-payments` | Erzeugte Anzahlungsrechnungen mit Versandstatus |
| `GET /api/down-payments/candidates?min_amount=200000&days=3` | Aufträge, die beim nächsten Lauf eine Rechnung bekämen |
| `POST /api/down-payments/run?min_amount=200000&rate=30&days=3&limit=5` | Rechnungen anlegen (Token) |
| `GET /api/down-payments/{nr}.pdf` | Anzahlungsrechnung als PDF |
| `POST /api/down-payments/{nr}/sent` | Versand protokollieren, Body `{"to": "..."}` (Token) |
| `GET /api/assembly/{auftrag}.pdf` | Montageunterlagen als PDF |

## Tests und CI

```bash
cd backend
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -v
```

- **23 Tests** in [`backend/tests/`](backend/tests/): ABC-Klassen, RFM-Segmente, Vorjahresvergleich und gleitender Durchschnitt, Kohorten, Tagesbericht (Kennzahlen, neue/inaktive Kunden, Segmentwechsel, Warnungen), Upsert im Sync, Snapshot, Bedarfsplanung (zweistufig), Anzahlungsrechnungen (Token, Idempotenz, PDF, Versand) sowie Hilfsfunktionen (Datum, CSV-Injection).
- Die Tests laufen gegen eine eigene Datenbank **`sap_test`**, die bei jedem Lauf neu aufgebaut und mit kleinen, bekannten Daten gefüllt wird. Die echten Daten werden nicht berührt; SAP wird nicht aufgerufen.
- **GitHub Actions** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) führt bei jedem Push die Backend-Tests mit einem PostgreSQL-Service-Container sowie Lint und Build des Frontends aus.

## Architektur

```
┌──────────────┐  fetch   ┌───────────────┐  OData v2 + APIKey  ┌────────────────────────┐
│ React (Vite) │ ───────▶ │ FastAPI       │ ──────────────────▶ │ SAP API Business Hub   │
│ :5173        │ ◀─────── │ :8000         │ ◀────────────────── │ Sandbox (S/4HANA Cloud)│
└──────────────┘   JSON   └───────────────┘        JSON         └────────────────────────┘
  Suche, Tabelle,          Key bleibt serverseitig,
  Details, Charts          Aggregation der Aufträge
                                  │ SQL                      ▲
                                  ▼                          │ sync.py (nachts, Delta)
                          ┌───────────────┐                  │
                          │ PostgreSQL    │ ◀────────────────┘
                          │ :5433 (Docker)│
                          └───────────────┘
```

| Endpunkt | Beschreibung |
|---|---|
| `GET /api/business-partners?q=Bank` | Suche nach Name oder Nummer (Pflichtparameter `q`); Antwort: `items` (max. 50), `total`, `limit` |
| `GET /api/business-partners/{id}` | Adresse und E-Mails eines Partners |
| `GET /api/sales-orders?page=1&page_size=20&status=A\|B\|C&customer=Name&customer_id=Nummer&date_from=JJJJ-MM-TT&date_to=JJJJ-MM-TT&currency=EUR` | Auftragsliste mit Paging (neueste zuerst), optional gefiltert; Antwort: `items`, `total`, `page`, `pageSize` |
| `GET /api/sales-orders/{id}/items` | Positionen eines Auftrags |
| `GET /api/currencies` | Währungen mit Anzahl Aufträge |
| `GET /api/sales-orders/products` (gleiche Filter wie die Liste) | Top 10 Produkte nach Nettowert (neueste 5.000 passende Positionen) |
| `GET /api/sales-orders/export.csv` (gleiche Filter wie die Liste) | CSV-Download (bis zu 5.000 Aufträge) |
| `GET /api/sales-orders/kpi` (gleiche Filter wie die Liste) | Kennzahlen des Zeitraums und der Vorperiode (ohne Datum: letzte 30 Tage) |
| `GET /api/briefing?ref=JJJJ-MM-TT&currency=USD&large_from=100000` | Tagesbericht aus PostgreSQL (Stichtag standardmäßig gestern): 30-Tage-Kennzahlen, Monat bis Stichtag, Auftragsbestand, Großaufträge, Konzentration, Top-Produkte, neue/inaktive Kunden, RFM-Segmentwechsel, Warnungen zum Sync |
| `GET /api/sales-orders/summary` (gleiche Filter wie die Liste) | Auswertung der neuesten 5.000 passenden Aufträge nach Tag/Monat und Kunde (mit Namen) |

## Technologien

- **Frontend:** React 19, TypeScript, Vite, Recharts
- **Backend:** Python, FastAPI, requests, python-dotenv, psycopg 3, fpdf2 (PDF)
- **Datenbank:** PostgreSQL 16 (Docker Compose)
- **Tests & CI:** pytest, GitHub Actions
- **Automatisierung:** n8n, OpenRouter (Gemini 2.5 Flash Lite), Telegram, E-Mail (SMTP)
- **Datenquelle:** SAP API Business Hub Sandbox (`API_BUSINESS_PARTNER`, `API_SALES_ORDER_SRV`, `API_BILL_OF_MATERIAL_SRV`, `API_MATERIAL_STOCK_SRV`, `API_PURCHASEORDER_PROCESS_SRV`)

## Starten

Voraussetzungen: Python 3.11+, Node.js 20+ und ein kostenloser API-Key vom [SAP API Business Hub](https://api.sap.com/).

### 1. Backend

```bash
cd backend
pip install -r requirements.txt
echo SAP_API_KEY=dein_api_key > .env
uvicorn main:app --port 8000
```

### 2. Datenbank und Sync (für „Analysen (SQL)“)

```bash
cp .env.example .env                 # POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD eintragen (Pflicht)
docker compose up -d                 # PostgreSQL auf 127.0.0.1:5433, Schema wird automatisch angelegt
echo "DATABASE_URL=postgresql://<benutzer>:<passwort>@127.0.0.1:5433/<datenbank>" >> backend/.env
cd backend && .venv/bin/python sync.py   # Erstimport (ca. 1–2 Minuten), danach nur noch Delta
```

Für die Anzahlungsrechnungen (n8n) zusätzlich einen zufälligen Token in `backend/.env` eintragen:

```bash
echo "AUTOMATION_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" >> backend/.env
```

Nächtlicher Sync per Cron (`crontab -e`):

```
30 2 * * * cd /home/yuichiro/projekte/SAP/backend && .venv/bin/python sync.py >> logs/sync.log 2>&1
```

Ohne Datenbank funktioniert der Rest der Oberfläche weiter; nur der Bereich „Analysen (SQL)“ zeigt dann einen Hinweis.

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

Anschließend [http://localhost:5173](http://localhost:5173) öffnen.

Der Vite-Dev-Server leitet alle Anfragen an `/api` an das Backend weiter (Proxy in `vite.config.ts`). Der Browser spricht also nur mit Port 5173. Läuft das Backend nicht auf Port 8000 (z. B. weil der Port belegt ist), die Adresse in `frontend/.env.local` eintragen (wird nicht eingecheckt) und `npm run dev` neu starten:

```bash
echo BACKEND_URL=http://localhost:8001 > .env.local
```

**Entwicklung auf einem entfernten Server (SSH / VS Code Remote):** Es reicht, Port **5173** weiterzuleiten. Port 8000 bzw. 8001 muss nicht weitergeleitet werden, weil der Proxy auf dem Server selbst zum Backend verbindet.

### 4. Automatisch starten (optional)

**Backend als systemd-Dienst** (läuft ab dem Systemstart, auch ohne Anmeldung; wichtig für den n8n-Tagesbericht). Datei `/etc/systemd/system/sap-backend.service`:

```ini
[Unit]
Description=SAP Dashboard Backend
After=network-online.target
Wants=network-online.target

[Service]
User=yuichiro
WorkingDirectory=/home/yuichiro/projekte/SAP/backend
ExecStart=/home/yuichiro/projekte/SAP/backend/.venv/bin/uvicorn main:app --host 0.0.0.0 --port 8001
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now sap-backend.service
journalctl -u sap-backend -f          # Logs ansehen
sudo systemctl restart sap-backend    # nach Code-Änderungen neu starten (sonst läuft der alte Code weiter)
```

Benutzer, Pfade und Port an die eigene Umgebung anpassen (hier: virtuelle Umgebung in `backend/.venv`, Port 8001 wie in `frontend/.env.local`).

**Frontend als VS-Code-Task:** `.vscode/tasks.json` startet `npm run dev` automatisch beim Öffnen des Ordners. Beim ersten Mal fragt VS Code, ob automatische Tasks erlaubt sind („Allow Automatic Tasks“ bzw. Befehl *Tasks: Manage Automatic Tasks*). Danach genügt es, den Ordner zu öffnen und [http://localhost:5173](http://localhost:5173) aufzurufen.

## Hinweise

- Die `.env`-Datei mit dem API-Key ist in `.gitignore` eingetragen und wird nicht eingecheckt.
- Die Sandbox enthält Testdaten: Viele Partner haben keine E-Mail-Adresse, die Aufträge sind nur in USD.
- Die Namenssuche unterscheidet in SAP zwischen Groß- und Kleinschreibung (`tolower()` wird nicht unterstützt). Das Backend probiert daher mehrere Schreibweisen (`specialty`, `Specialty`, `SPECIALTY`) und berücksichtigt höchstens 20 passende Kunden.
- Die Sortierung nutzt `CreationDate` und `SalesOrder` als zweiten Schlüssel, damit die Reihenfolge beim Blättern stabil bleibt.
- Das Datum wird in UTC umgerechnet; in anderen Zeitzonen kann ein Auftrag um einen Tag abweichen.
- Die Auswertung berücksichtigt höchstens die neuesten 5.000 passenden Aufträge (Hinweis „Basis: …“ in der Oberfläche) und zählt nur die Hauptwährung (keine Währungsumrechnung). Mit Zeitraum oder Kunde lässt sich die Basis eingrenzen. Bei weniger als drei Monaten Daten wird nach Tag gruppiert.
- **Anfragelimits der SAP-Sandbox:** Die Sandbox erlaubt nur wenige Anfragen pro Sekunde („Spike arrest“) und ein begrenztes Kontingent („Rate limit quota“). Der Client in `sap_client.py` begrenzt deshalb parallele Anfragen, wiederholt bei kurzzeitigen Fehlern, und speichert identische Anfragen 60 Sekunden zwischen. Ist das Kontingent erschöpft, zeigt die Oberfläche eine verständliche Meldung; es hilft nur Abwarten.
- Die Währungsliste prüft eine feste Kandidatenliste (USD, EUR, AUD, GBP, ...), weil die API keine Gruppierung anbietet; sie wird einmal pro Backend-Start geladen.
- SAP lehnt Leerzeichen im Nummernfeld ab; die Nummernsuche wird daher nur bei gültigen Nummern (max. 10 Zeichen) ergänzt.
