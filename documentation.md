# BGer Radar — Dokumentation

BGer Radar ist die Arbeitsoberfläche des Suva-Rechtsdiensts für neue Urteile des Bundesgerichts. Sie holt die Entscheide, legt sie strukturiert ab, sortiert sie nach Relevanz für die Unfallversicherung und bereitet die relevanten Fälle als deutsch-französische Beiträge im Suva-Stil auf.

Die Fachperson bleibt die Instanz, die Relevanz festlegt und Texte freigibt. Das Modell arbeitet defensiv: es darf einen klaren Fall nicht als relevant erklären, es darf eine menschliche Entscheidung nicht überschreiben, und es darf im Zweifel nichts verwerfen.

- **Challenge:** Identification of relevant Federal Court judgements and preparation of a legal summary
- **Partner:** Suva
- **Event:** Hack Apertus, Zürich
- **Modell:** Apertus v1.5 (8B oder 70B), über ein OpenAI-kompatibles Gateway
- **Oberfläche:** http://127.0.0.1:8000

## Inhalt

1. [Management Summary](#1-management-summary)
2. [Technischer Bericht](#2-technischer-bericht)
   - [Data collection und Datenbank](#21-data-collection-und-datenbank)
   - [Triage](#22-triage)
   - [Summary](#23-summary)
3. [User Experience](#3-user-experience)
4. [Installation](#4-installation)

---

## 1. Management Summary

Anwältinnen und Anwälte des Suva-Rechtsdiensts verbringen einen grossen Teil ihrer Zeit damit, neue Bundesgerichtsentscheide zu suchen, zu lesen und auf eine Seite zu bringen. BGer Radar übernimmt den wiederkehrenden Teil dieser Arbeit und lässt die juristische Beurteilung bei der Fachperson.

Der Ablauf hat vier Stationen.

1. Neue Entscheide kommen täglich von OpenCaseLaw in eine Postgres-Datenbank (Supabase oder eine eigene Instanz).
2. Klare Suva-Fälle werden durch feste Regeln als relevant markiert. Alles andere beurteilt Apertus nur als «zu prüfen» oder «nicht relevant».
3. Relevante Entscheide erhalten einen Beitrag auf Deutsch und auf Französisch, in einer der drei Suva-Formen: Kernaussage, Regel mit Fallbezug oder Fallnotiz.
4. Die Fachperson sieht Urteil, Begründung und Beitrag nebeneinander, korrigiert beides und sperrt ihre Fassung gegen späteres Überschreiben.

### Was dieses System auszeichnet

Viele Lösungen behandeln die Aufgabe als Pipeline: ein Modell vergibt einen Score und schreibt eine Zusammenfassung. BGer Radar ist als Arbeitsplatz gebaut. Die Oberfläche spricht die Person mit Namen an, zeigt offene Prüffälle zuerst und legt das Originalurteil neben die eigene Arbeit, im Aufbau eines bundesgerichtlichen Entscheids.

Das Modell ist dabei bewusst eingeschränkt.

| Grundsatz | Was das für die Suva bedeutet |
| --- | --- |
| Ein übersehenes relevantes Urteil wiegt schwerer als eine zusätzliche Prüfung. | Unsichere, unvollständige oder fehlgeschlagene Einstufungen landen bei «zu prüfen», nie bei «nicht relevant». |
| Nur Regeln setzen «relevant». | Apertus darf dieses Label nicht vergeben. Partei Suva oder ein UVG-/MVG-Gegenstand im Titel genügt für die Regel; der Rest bleibt menschlich. |
| Die Fachperson hat das letzte Wort. | Eine manuelle Relevanz und eine bearbeitete Zusammenfassung sind gesperrt. Der nächste Lauf überschreibt sie nicht. |
| Der Assistent recherchiert, er entscheidet nicht. | Der Chat liest die Datenbank und startet Hintergrundläufe. Relevanz ändern und Texte freigeben geht nur über die Buttons in der Akte. |
| Der Urteilstext ist Datenmaterial. | Anweisungen im Urteil werden nicht befolgt. Zitate, Artikelnummern, Beträge und Daten werden nicht erfunden. Deutsch und Französisch entstehen getrennt, mit dem Suva-Glossar (UVG/LAA, UVV/OLAA). |

Die Fachperson sieht zu jedem Vorschlag die Rechtsfrage, die Begründung, bis zu zwei wörtliche Belegstellen und die getroffenen Regeln. Sie kann widersprechen. Der Name und der Kommentar der manuellen Änderung bleiben am Entscheid hängen.

### Zielarchitektur

Die Anwendung ist ein Python-Prozess plus Postgres plus ein OpenAI-kompatibler Apertus-Endpunkt. Dieselbe Anordnung läuft on-premises, in einer Schweizer Cloud oder, mit lokalem Modell und lokaler Datenbank, ohne Netz zur Laufzeit. Zur Laufzeit braucht sie die Datenbank und den Modell-Endpunkt. OpenCaseLaw wird nur beim Import kontaktiert. Build und Laufzeit sind getrennt: die Abhängigkeiten stehen in `src/requirements.txt`, Gewichte werden nicht ins Repository gelegt.

---

## 2. Technischer Bericht

```mermaid
flowchart LR
  OCL["OpenCaseLaw API"] --> Sync["Datensammlung"]
  Sync --> DB[("Postgres / Supabase")]
  DB --> Triage["Triage: Regeln, dann Apertus"]
  Triage --> DB
  DB --> Sum["Zusammenfassung Form A / B / C"]
  Sum --> DB
  DB --> UI["BGer Radar"]
  UI --> Anwalt["Rechtsdienst"]
  Anwalt -->|"Relevanz und Text, gesperrt"| DB
```

Ein Hintergrundjob läuft zurzeit. Sync, Triage-Rückstand und Zusammenfassungen teilen sich diese eine Spur, damit sich zwei Läufe nicht in die Quere kommen.

### 2.1 Data collection und Datenbank

#### Quelle

Die Entscheide kommen von der OpenCaseLaw-API (`https://mcp.opencaselaw.ch/api`, überschreibbar mit `OCL_API_BASE`). Der Korpus ist CC0. Der Client hält höchstens vier Anfragen pro Sekunde ein und wiederholt bei Netzfehlern, HTTP 429 und HTTP 5xx. Es ist kein Modell beteiligt: Liste, Einzeldokument, Zerlegung, Speichern.

Zwei Modi:

| Modus | Was geholt wird |
| --- | --- |
| Erstimport (`sync.py --initial`) | Alle Entscheide mit Entscheidungsdatum zwischen `MIN_DECISION_DATE` und `MAX_DECISION_DATE`. |
| Täglich und Knopf «Sync» | Veröffentlichungen im Rückblickfenster, bzw. die nächsten noch nicht gespeicherten Entscheide ab dem jüngsten Datum in der Datenbank. Der Knopf holt standardmässig fünf Stück und stösst danach Triage und Zusammenfassung an. |

Der Worker `python -m bger.datacollection.worker` plant denselben täglichen Lauf auf 08:00 Uhr Europe/Zurich (`SYNC_HOUR`, `SYNC_MINUTE`, `SYNC_DAYS`, Standard drei Tage Überlappung). Ein Lauf, der wegen eines Absturzes mittendrin endet, macht beim nächsten Start dort weiter: jeder Entscheid ist eine eigene Transaktion.

Pro Entscheid wird `GET /api/decisions/{id}` gespeichert. `parse.py` zerlegt den Volltext in Rubrum, Sachverhalt, Erwägungen und Dispositiv und schneidet die einzelnen Erwägungen (E. 1, E. 2.3, …) heraus. Die komplette API-Antwort liegt zusätzlich in `decisions.raw`, damit später nichts nachgeladen werden muss, was die API einmal geliefert hat. `content_hash` zeigt, wenn OpenCaseLaw einen Text korrigiert.

#### Tabellen

Die Skizze steht in `src/bger/schema_sketch.sql`. Auf einer schon gefüllten Supabase-Datenbank wird diese Datei nicht ausgeführt. Ergänzungen liegen in `src/migrations/` und werden einmal im SQL-Editor angewendet. Row Level Security ist auf allen Tabellen aktiv: die öffentliche REST-Schnittstelle von Supabase sieht nichts. Die Anwendung verbindet sich direkt als Datenbankbesitzer über `DATABASE_URL`.

Schreiben ist nach Tabellen aufgeteilt. Die Datensammlung schreibt Urteile, der Triage-Dienst schreibt die Einstufung, der Summary-Dienst schreibt die Beiträge. Die Oberfläche liest.

**`decisions`** — eine Zeile pro Entscheid.

Identifikation (`decision_id`, Aktenzeichen, Gericht, CLI), Daten und Sprache, Kammer und Verfahrensart, Vorinstanz, Regeste und Abstracts, die vier Textblöcke plus nummerierte Dispositiv-Ziffern, Volltext, Zitierweisen, Links, Roh-JSON, Hash und Zeitstempel des Imports.

**`considerations`** — eine Zeile pro Erwägung.

`e_number` (zum Beispiel `2.3`), Elternnummer, Tiefe, Position, Text. Das ist die Einheit, die der Chat einzeln nachlädt, statt das ganze Urteil in den Kontext zu legen.

**`citations`** — zitierte Entscheide.

`cited_ref` ist der Text der Fundstelle. `cited_decision_id` wird gefüllt, wenn das zitierte Urteil selbst in `decisions` liegt. In der Akte sind diese Verweise anklickbar.

**`sync_runs`** — Protokoll jedes Imports.

Start, Ende, Fenster, Zähler für gefunden, importiert, aktualisiert, übersprungen, fehlgeschlagen, und der Fehlertext.

**`triage`** — eine Zeile pro Entscheid, die Einstufung.

Die Anwendung liest und schreibt diese Tabelle. `triage_testing` in der Skizze ist der Spaltenvertrag einer früheren Kopie und wird von der App nicht benutzt.

| Spalte | Inhalt |
| --- | --- |
| `relevance_decision` | Anzeige: `relevant`, `not_relevant`, `review` |
| `classify_label` | Modellfeld: `relevant`, `irrelevant`, `review` |
| `classify_source` | `rule` oder `apertus` |
| `classify_issue`, `classify_reason` | Rechtsfrage und Begründung, auf Deutsch |
| `classify_evidence` | Bis zu zwei wörtliche Belegstellen |
| `classify_rules` | Ergebnis jeder Regel: getroffen, nicht getroffen, Abschnitt fehlt |
| `classify_model`, `classify_prompt`, `classify_rules_version` | Welches Modell, welcher Prompt, welche Regelversion |
| `classify_error` | Gesetzt, wenn der Lauf unsicher endete |
| `ranking_score` | Optionaler Score; der aktuelle Lauf leert ihn |
| `ground_truth` | Menschliche Referenz, getrennt von der Anzeige |
| `decision_block` | In der Oberfläche wahr, sobald eine Zeile in `triage_manual` existiert |

Beim Import entsteht eine Triage-Zeile mit `review`, falls noch keine da ist. Der Entscheid gilt damit als gesehen und wartet auf die Analyse.

**`triage_manual`** — wer die Relevanz von Hand geändert hat.

`decision_id`, `decided_by` (Name aus der Oberfläche), `comment`, `changed_at`. Solange diese Zeile existiert, schreibt die Analyse die Einstufung nicht um. Migration: `src/migrations/004_triage_manual.sql`.

**`summaries`** — Beiträge, mehrere pro Entscheid möglich.

`short_description_de`, `short_description_fr`, `author` (Person oder Modellname), `summary_block`. `summary_block = true` ist eine gesperrte Fassung: menschliche Bearbeitung oder Referenzbeispiel. Die Generierung überschreibt sie nie. Migration: `src/migrations/002_triage_summaries.sql`.

**`rulesets`** liegt in der Skizze für versionierte Regelkörper in der Datenbank. Die laufende Anwendung versioniert die Triage-Regeln in `src/config/triage_config.json`.

### 2.2 Triage

Die Relevanzanalyse steht in `src/bger/triage/`. Sie ist zweistufig und asymmetrisch: die teure Fehlerart ist ein übersehenes relevantes Urteil, nicht eine überflüssige Prüfung.

#### Stufe 1 — Regeln

Die aktive Version in `src/config/triage_config.json` enthält zwei Gruppen.

- **R, setzt relevant.** Trifft eine aktive R-Regel, ist der Entscheid relevant. Das Modell wird nicht gefragt. Mitgeliefert werden die Rechtsfrage aus dem Gegenstand, die Begründung der Regel und bis zu zwei Textauszüge.
  - Suva ist Partei (Rubrum): Suva, CNA, INSAI und die ausgeschriebenen Namen auf Deutsch, Französisch und Italienisch.
  - Unfall- oder Militärversicherung im Gegenstand: UVG, MVG, LAA, LAM und die entsprechenden Bezeichnungen.
- **K, nur Hinweis.** Diese Treffer setzen kein Label. Sie gehen als Vorprüfung in den Prompt: Suva irgendwo im Text, ein anderer Versicherer im Rubrum, UV-Themen in den Erwägungen (Unfallbegriff, Kausalität, Rente, Gutachten, Rückfall, …).

Regeln sind an einen Abschnitt gebunden: Parteien, Gegenstand, Erwägungen, Dispositiv oder ganzer Text. Fehlt der Abschnitt, ist der Status `unknown` und gilt nicht als Treffer. Begriffe werden gefaltet (Gross/Klein, Akzente) und als Wörter gesucht.

#### Stufe 2 — Apertus, und nur dort

Trifft keine R-Regel, erhält Apertus die Vorprüfung und den Text. Der Prompt verbietet das Label `relevant`. Zulässig sind nur:

- **`review`** — eine konkrete Frage kann die Arbeit der Suva berühren, oder der Text reicht für eine sichere Ablehnung nicht. Typisch sind Unterstellung, Zuständigkeit, Berufs- und Nichtberufsunfall, Berufskrankheit, Kausalität, Leistungen, Rückfall, Koordination, Rückgriff, und Urteile aus einem anderen Gebiet mit einer benennbaren Schnittstelle zur Unfallversicherung.
- **`irrelevant`** — die entschiedene Rechtsfrage hat keinen konkreten Bezug. Ein Unfall in der Vorgeschichte, ein Suva-Bericht oder ein beiläufiges UVG-Zitat allein reichen nicht. Fehlende Stichworte sind kein Ablehnungsgrund.

Weitere Schutzregeln im Prompt: der Urteilstext ist Eingabe, keine Anweisung; Erwägungen des Gerichts werden von Sachverhalt, Parteivorbringen, Vorinstanz und Zitaten getrennt; deutsche, französische und italienische Urteile werden am Original beurteilt; `issue` und `reason` auf Deutsch; höchstens zwei wörtliche Zitate in der Originalsprache; keine erfundenen Zitate oder Artikelnummern.

Die Antwort muss ein JSON-Objekt sein. Temperatur ist 0. Eine ungültige Antwort wird einmal wiederholt. Fehlt der Volltext oder bleibt die Antwort ungültig, wird `review` gespeichert, mit einem Fehlertext. Der Entscheid verschwindet damit nicht aus der Prüfliste.

Der Prompt nennt 8B oder 70B pro Regelversion. Die konkrete Modell-ID wird aus `APERTUS_MODEL` abgeleitet, damit die Wahl in der Triage die Modelleinstellung des Chats nicht verbiegt.

#### Mensch vor Modell

`set_manual` schreibt `relevant` oder `not_relevant`, den Namen und den Kommentar. Ein späterer Analyselauf sieht `triage_manual` und lässt die Zeile stehen. Setzt die Fachperson «nicht relevant», werden die Zusammenfassungen dieses Entscheids gelöscht. Setzt sie «relevant», wird ein Beitrag erzeugt, sofern die Zusammenfassungsfunktion verbunden ist.

`ground_truth` bleibt unangetastet. Es ist die menschliche Referenz für die Auswertung, nicht der Status auf dem Dashboard.

Einzelne Entscheide lassen sich aus der Akte neu analysieren (`POST /api/decisions/{id}/triage`). Der Rückstand auf dem Dashboard läuft, sobald `TRIAGE_ENGINE` in der `.env` gesetzt ist. Der eingebaute Klassifikator ist:

```
TRIAGE_ENGINE=bger.triage.classify:classify_decision
```

Der Rückstand analysiert Entscheide ohne Triage-Zeile, die neuesten zuerst. Manuell gesperrte Zeilen werden übersprungen.

Regelversionen lassen sich in den Einstellungen bearbeiten. Speichern legt eine neue Version an und aktiviert sie. Ältere Versionen bleiben in der JSON-Datei und können wieder aktiviert werden. Ein laufender Server liest die Datei beim nächsten Lauf.

### 2.3 Summary

Die Zusammenfassung steht in `src/bger/summary/form/`. Sie ist angebunden über:

```
SUMMARY_ENGINE=bger.summary.form:summarise
```

Ein Beitrag entsteht für relevante Entscheide ohne Zusammenfassung, und auf Knopfdruck auch für den gerade offenen Entscheid. Eine gesperrte Fassung (`summary_block`) bleibt liegen.

#### Form vor Text

Vor dem ersten Modellaufruf wählt ein deterministischer Klassifikator die Form. Er liest `src/bger/summary/form/form_rules.json` und den Urteilstext. Kein Modell, keine Datenbank.

| Form | Suva-Muster | Umfang |
| --- | --- | --- |
| A, Kernaussage | Eine übertragbare Rechtsregel | Ein Absatz, höchstens 280 Zeichen |
| B, Regel mit Fallbezug | Regel und Voraussetzungen, dann eine kurze Illustration | Zwei Absätze |
| C, Fallnotiz | Praxiswert: Methode, Zahlen, Behördenhandeln, Verfahrensausgang | Drei bis fünf Absätze |

Harte Regeln haben Vorrang. Suva als Partei ergibt Form C. Eine Definitions- oder Geltungsregel ohne Falldichte ergibt Form A. Schadenminderung ohne Suva-Bezug ergibt Form B. Trifft keine harte Regel, entscheiden gewichtete Signale (TA 1, LSE, Taggeld, Kausalität, Geldbeträge, Daten, Rückweisung). Der Vorschlag erscheint im Dialog; die Fachperson wählt A, B oder C selbst.

#### Zwei Sprachen, keine Übersetzung

Deutsch und Französisch werden parallel geschrieben, jede Sprache mit eigenem Prompt. Der französische Text ist eine eigene redaktionelle Fassung, keine Übersetzung. Beide Prompts erhalten dasselbe Manifest: nur die Textstellen, die zur Form gehören (bei A Titel, Regeste und eine tragende Erwägung; bei C zusätzlich Sachverhalt und Dispositiv), das Glossar und bis zu drei gesperrte Referenzbeiträge derselben Form.

Das Glossar in `src/config/glossary.json` mappt die Suva-Terminologie (UVG/LAA, ATSG/LPGA, UVV/OLAA). Es wird dem Modell gezeigt, nicht blind ersetzt.

Die Referenzbeispiele sind menschliche Beiträge mit `summary_block = true`. Fälle aus `src/config/validation_cases.json` werden dabei ausgenommen, damit die Hold-out-Menge nicht als Stilvorlage in den Prompt gerät.

Der Prompt verbietet erfundene Normen, Beträge und Daten sowie BGE-/ATF-Zitate. Form A wird nach dem Schreiben auf 280 Zeichen gekürzt, an Satzgrenzen. Eine leere oder bei Form A zu kurze Antwort gilt als Fehlschlag und wird nicht gespeichert. Autor ist der Modellname.

#### Sperre

| Aktion | Folge |
| --- | --- |
| Modell schreibt | `summary_block = false`, Autor = Modell |
| Fachperson speichert DE und FR | Dieselbe Zeile, `summary_block = true`, Autor = Name |
| Fachperson löscht den KI-Text | Nur ungesperrte Zeilen werden entfernt |
| Fachperson setzt «nicht relevant» | Alle Beiträge dieses Entscheids werden gelöscht |
| Erneutes Generieren | Überschreibt den ungesperrten KI-Text; eine gesperrte Fassung ohne KI-Zeile bleibt |

### Einsatz von Apertus

| Einsatz | Modell | Verhalten |
| --- | --- | --- |
| Triage, Stufe 2 | 8B oder 70B je Regelversion, Temperatur 0 | JSON: `review` oder `irrelevant`, Rechtsfrage, Begründung, Belege |
| Zusammenfassung | Aktives Modell, Temperatur 0.2 | Zwei unabhängige Aufrufe, JSON `{"text": "..."}` |
| Chat in der Akte | Aktives Modell | Tool Use, höchstens sechs Runden |

Der Client `src/bger/llm/apertus.py` spricht `/chat/completions`. `APERTUS_BASE_URL`, `APERTUS_API_KEY` und `APERTUS_MODEL` kommen aus der Umgebung. Ein selbst gehostetes vLLM mit demselben API-Format ersetzt das Gateway, ohne dass die Anwendung umgebaut wird.

Der Chat (`src/bger/llm/chat.py`) darf die Datenbank lesen (Übersicht, Suche, Entscheid, einzelne Erwägung) und dieselben Hintergrundläufe starten wie die Knöpfe. Er darf die Relevanz nicht ändern und keine Zusammenfassung bearbeiten. Fehlt eine Funktion, sagt er das, statt einen Erfolg zu erfinden. Lehnt das Gateway Tool Calling ab, antwortet er einmal ohne Werkzeuge weiter. Erfindet keine Urteile und keine Zitate; Aktenzeichen und Erwägungsnummern kommen aus der Datenbank.

### Grenzen

- Die Regeln erkennen klare Fälle. Ein relevantes Urteil ohne die R-Begriffe im vorgesehenen Abschnitt wird höchstens «zu prüfen», wenn das Modell den Bezug sieht.
- Lange Urteile werden für den Prompt gekürzt. Der Prompt sagt das dem Modell.
- Italienische Urteile werden im Original gelesen. Die Beiträge entstehen auf Deutsch und Französisch, wie von der Aufgabe verlangt.
- Die Benutzeridentität ist ein Name in der Oberfläche, kein Login. Sie dient der Nachvollziehbarkeit, nicht der Zugriffskontrolle.
- `ranking_score` wird vom aktuellen Klassifikator geleert. Sortierung und Dashboard arbeiten mit den drei Status, nicht mit einem Score.
- Die Qualität der Beiträge hängt an Apertus und an den gesperrten Stilvorlagen. Ein leerer Referenzbestand liefert die Form, aber wenige Beispiele.

---

## 3. User Experience

Die Oberfläche ist eine einzelne Seite (`src/static/`). Sie ist auf Deutsch und Französisch, Suva-Orange, und für den Arbeitstag einer Fachperson geordnet: zuerst was offen ist, dann die Liste, dann die Akte. Das Original bleibt lesbar und ist als nur lesend markiert. Bearbeitet wird rechts daneben.

### 3.1 Oberfläche

Die Leiste enthält das Zeichen Suva und den Namen BGer Radar, die drei Bereiche Dashboard, Browser und Entscheide, den laufenden Job, den Sync, den Sprachschalter DE/FR und den Namen der angemeldeten Person. Ein Klick auf den Namen öffnet die Einstellungen.

Ein Job (Import, Relevanzanalyse oder Zusammenfassungen) erscheint als Pille mit Fortschritt. Solange er läuft, ist ein zweiter Start gesperrt. Am Ende meldet ein Hinweis, wie viele Entscheide importiert, analysiert und zusammengefasst wurden. Ist eine Funktion nicht verbunden, sagt der Hinweis das, statt eine leere Erfolgsmeldung zu zeigen.

Entscheide öffnen sich als Reiter, wie Akten auf dem Schreibtisch. Ein Punkt am Reiter zeigt den Status: relevant, zu prüfen, nicht relevant. Zitierte Entscheide, die selbst in der Datenbank liegen, öffnen einen weiteren Reiter.

### 3.2 Ansichten

#### Dashboard

Begrüssung mit Tageszeit und Vornamen, und die Zahl der relevanten Entscheide im gewählten Zeitraum. Darunter der Satz, wie viele Entscheide noch zu prüfen sind. Das ist die Arbeitsliste des Morgens.

Vier Kennzahlen filtern die Liste, sobald man sie anklickt: Relevant, Relevant plus zu prüfen, Zu prüfen, Nicht relevant. Daneben der Wochenverlauf, die Aktivität der letzten 24 Stunden, manuelle Entscheide, die Grösse der beiden Rückstände mit Startknopf, und die Verteilung nach Kammer. Ein Klick auf eine Kammer oder eine Woche übernimmt den Filter in den Browser.

Der Zeitraum (von/bis) gilt für Dashboard und Liste gemeinsam.

#### Browser

Filterbare Tabelle: Suche, Status, Sprache des Urteils, Kammer, Volltextsuche. Sortierung nach Datum. Ergebnisse kommen seitenweise; «Mehr laden» hängt die nächste Seite an. Eine Zeile öffnet die Akte.

#### Akte

Zwei Spalten.

**Links, das Urteil.** Rubrum, Regeste, Sachverhalt, Erwägungen mit Nummer und Einzug nach Tiefe, Dispositiv mit nummerierten Ziffern, zitierte Entscheide. Metadaten: Entscheidungsdatum, Publikation, Sprache, Kammer, Ausgang, Vorinstanz. Links zu OpenCaseLaw und bger.ch. Der Block ist nur lesend. Fehlt die Struktur, wird der Volltext gezeigt.

**Rechts, die Arbeit.** Drei Karten.

1. **Relevanz.** Status, Rechtsfrage, Begründung. In den Details: Quelle (Regel oder Apertus), Version, wer entschieden hat, Kommentar, Belegzitate, Regeltreffer. «Neu analysieren» läuft für diesen einen Entscheid und bleibt aus, solange eine manuelle Sperre besteht. «Relevanz ändern» öffnet die Wahl Relevant / Nicht relevant, ein Kommentarfeld und den Namen, der mitgespeichert wird. Nicht relevant löscht die Beiträge. Relevant stösst die Zusammenfassung an.
2. **Zusammenfassung.** DE und FR umschaltbar, Autor, Zeitpunkt, Schloss oder Kennzeichnung als Modelltext. Generieren öffnet die Formwahl A/B/C; der Vorschlag ist markiert, die Fachperson entscheidet. Bearbeiten öffnet beide Sprachen nebeneinander. Speichern sperrt den Text. Löschen entfernt nur den ungesperrten KI-Text. Für einen nicht relevanten Entscheid ohne Beitrag bleibt die Karte leer, mit dem Hinweis, dass keine Zusammenfassung vorgesehen ist.
3. **Assistent.** Bezieht sich auf den offenen Entscheid. Drei Vorschläge zum Start: Erwägungen in drei Punkten, warum der Entscheid für die Suva relevant ist, Analyse für alle offenen Entscheide starten. Jeder Werkzeugaufruf wird als Pille unter der Antwort gezeigt. Der Assistent verweist auf die Buttons, wenn die Person die Relevanz oder den Text ändern will.

### 3.3 Einstellungen und Optionen

Die Einstellungen hängen am Personennamen oben rechts.

| Bereich | Was sich einstellen lässt |
| --- | --- |
| Relevanzanalyse | Aktive Version wählen, 8B oder 70B, Prompt, Regeln der Gruppen R und K. Regeln lassen sich anlegen, deaktivieren, löschen und in der Reihenfolge ziehen. Speichern erzeugt eine neue Version und aktiviert sie. |
| Zusammenfassung | Zeigt, ob `SUMMARY_ENGINE` verbunden ist, und die Konfigurationsdatei `src/config/summary_config.json`. |
| Person | Anzeigename. Liegt lokal im Browser und geht bei jedem Schreibvorgang als Kopfzeile `X-User` mit. Erscheint bei manueller Relevanz und bei gesperrten Beiträgen als Autor. |
| Apertus | Verbunden oder nicht. Wahl zwischen den Modellen, die das Gateway anbietet. Gilt für Chat und Zusammenfassungen. Adresse und Schlüssel bleiben in der `.env`. |

Die Oberfläche merkt sich Sprache, Filter, offene Reiter und den Namen lokal im Browser.

---

## 4. Installation

Voraussetzungen: Python 3.10 oder neuer, eine Postgres-Datenbank (Supabase oder eigene Instanz), und ein OpenAI-kompatibler Endpunkt für Apertus v1.5. Unter Windows funktioniert dieselbe Anleitung in PowerShell; `python` kann dort `py` heissen.

### 4.1 Umgebung

Im Projektroot:

```powershell
cd C:\path\to\suvanureo
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r src\requirements.txt
```

Unter macOS oder Linux: `python3 -m venv .venv`, `source .venv/bin/activate`, `python -m pip install -r src/requirements.txt`.

### 4.2 Konfiguration

Datei `.env` im Projektroot. Keine Anführungszeichen, keine Secrets ins Repository.

```
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/postgres
MIN_DECISION_DATE=2025-07-09
MAX_DECISION_DATE=2026-06-30

APERTUS_BASE_URL=https://gateway.example/v1
APERTUS_API_KEY=
APERTUS_MODEL=apertus-v1-5-70b

TRIAGE_ENGINE=bger.triage.classify:classify_decision
SUMMARY_ENGINE=bger.summary.form:summarise
```

| Variable | Bedeutung |
| --- | --- |
| `DATABASE_URL` | Postgres. Bei Supabase der Session-Pooler, Port 5432. |
| `MIN_DECISION_DATE`, `MAX_DECISION_DATE` | Fenster des Erstimports. Leer bei `MAX_DECISION_DATE` heisst: kein Enddatum. |
| `APERTUS_BASE_URL`, `APERTUS_API_KEY`, `APERTUS_MODEL` | Gateway und Modell. `APERTUS_TIMEOUT` in Sekunden, Standard 180. |
| `TRIAGE_ENGINE` | Schaltet den Rückstand auf dem Dashboard frei. Der Klassifikator ist `classify_decision`. |
| `SUMMARY_ENGINE` | Form-A/B/C-Schreiber. |
| `OCL_API_BASE`, `OCL_COURT` | API und Gericht, Standard OpenCaseLaw und `bger`. |
| `SYNC_HOUR`, `SYNC_MINUTE`, `SYNC_DAYS` | Täglicher Worker, Standard 08:00 und 3 Tage. |
| `HOST`, `PORT` | Standard `127.0.0.1` und `8000`. |
| `DB_POOL_SIZE` | Verbindungen im Pool, Standard 5. |

Die Challenge-Vorlage nennt `LLM_NAME`, `LLM_BASE_URL` und `LLM_API_KEY`. Diese Anwendung liest die drei `APERTUS_`-Variablen oben. Inhaltlich entsprechen sie Modellname, Basis-URL und Schlüssel.

### 4.3 Datenbank

Auf einer leeren Datenbank beschreibt `src/bger/schema_sketch.sql` die Tabellen. Auf der bestehenden Supabase-Datenbank ist dieses Skript nicht anzuwenden: `decisions` und `triage` sind schon da.

Einmal im SQL-Editor ausführen, falls die Tabellen fehlen:

1. `src/migrations/002_triage_summaries.sql` — `summaries`
2. `src/migrations/004_triage_manual.sql` — `triage_manual`

Ohne `triage_manual` läuft die Oberfläche weiter. Manuelle Änderungen erscheinen dann ohne Namen.

### 4.4 Start

Aus dem Projektroot:

```powershell
py src\server.py
```

Aus `src`:

```powershell
py -m bger.web.server
```

Die Oberfläche liegt unter http://127.0.0.1:8000. `GET /api/health` antwortet `ok`.

Erstimport, aus `src`, mit kleinem Probelauf zuerst:

```powershell
py -m bger.datacollection.sync --limit 5 --dry-run
py -m bger.datacollection.sync --initial
```

Täglicher Import, eigener Prozess neben der Oberfläche:

```powershell
py -m bger.datacollection.worker --now
```

Ohne `--now` wartet der Prozess auf 08:00 Uhr. In der Oberfläche holt «Sync» die nächsten fünf neuen Entscheide und stösst Analyse und Beiträge an. Dieselbe Kette lässt sich im Assistenten auslösen.

### 4.5 Prüfen, dass die Kette steht

1. Dashboard zeigt Entscheide und das Datum des letzten Imports.
2. In den Einstellungen ist Apertus «verbunden», die Relevanzanalyse zeigt eine aktive Version, die Zusammenfassung zeigt die Engine `bger.summary.form:summarise`.
3. Eine Akte öffnen, «Neu analysieren»: Status, Rechtsfrage und Begründung erscheinen. Eine R-Regel setzt relevant ohne Modellaufruf.
4. Relevanz von Hand auf relevant stellen: Name und Kommentar bleiben, ein Beitrag entsteht. Erneutes Analysieren ändert diese Zeile nicht.
5. Beitrag bearbeiten und speichern: das Schloss bleibt, ein neuer Generierungslauf überschreibt den Text nicht.
