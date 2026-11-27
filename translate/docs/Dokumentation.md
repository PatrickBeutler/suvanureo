# Dokumentation · Suva-Redaktion V9

Automatische Erstellung praxisorientierter Suva-Kurzbeiträge auf **Deutsch** und **Französisch** aus vollständigen Schweizer Bundesgerichtsurteilen.

## Architekturübersicht

![Neue Architektur V9 – Automatische juristische Redaktion DE/FR](Architektur_V9.jpg)

Ziel ist nicht eine allgemeine Zusammenfassung, sondern die Nachbildung der redaktionellen Arbeitsweise anhand der Trainingspaare Originalurteil ↔ Suva-Beitrag.

### Zentrale Regeln

- DE und FR entstehen **unabhängig** aus dem Original (keine Übersetzung voneinander).
- Beide Sprachen teilen dieselbe **Inhaltsauswahl** (Selection Manifest).
- Keine Beitragsform, keine Zielabsatzzahl, keine erzwungene Verfahrenschronik.
- Keine fallspezifischen Gold-Hinweise im produktiven Pfad.
- Keine erfundenen Tatsachen, Normen oder Fundstellen.
- Keine stille Kürzung des Originalurteils.

---

## Pipeline

| Stufe | Aufgabe | Ergebnis |
|-------|---------|----------|
| **1 Extractor** | Verlustfreie Segmentierung, juristische Einheiten mit Fundstellen | Strukturierte Units |
| **2 Retriever** | Hybrid-Suche in 45 Trainingsfällen (Normen, Fragen, Profil; k = 3) | Ähnliche Referenzfälle |
| **3 Selector** | Redaktionelle Auswahl für die Suva-Praxis | Gewählt / weggelassen |
| **4 Selection Manifest** | Gemeinsame strukturierte Grundlage ohne Fliesstext | JSON-Manifest |
| **5 Writer DE ∥ Writer FR** | Unabhängige Sprachredaktion aus Original + Manifest + Sprachbeispielen | Text DE, Text FR |
| **6 Verifier** | Quellentreue, Normen, Zahlen, Rollen; danach automatische Nachkorrektur | Korrigierte Texte + Status |

### Daten und Konfiguration

- **Referenzdatenbank** (`data/reference_index.jsonl`): 45 Trainingsfälle mit Original, DE-/FR-Referenz, ausgewählten und ausgelassenen Stellen. Validierungsfälle sind ausgeschlossen.
- **Konfiguration** (`config/suva_v9.json`): redaktionelle Regeln, Sprachprofile, Retriever, Verifier, Modellparameter.
- **Glossar** (`config/glossary.json`): Terminologiehinweise, z. B. UVV ↔ OLAA (keine blinden Ersetzungen).

---

## Benutzeroberfläche

Drei Spalten:

1. **Links** – Urteil laden und steuern  
   - `.txt laden` / Text einfügen  
   - `1. Stellen vorschlagen`  
   - `2. DE und FR schreiben`
2. **Mitte** – Vorschläge für Stellen (Häkchen setzen oder entfernen)
3. **Rechts** – generierte Beiträge DE und FR

Oben zeigt die Leiste **Als Nächstes**, was der aktuelle Schritt ist. Nach dem Schreiben läuft bei Bedarf eine **automatische Nachkorrektur**; schwere Restpunkte erscheinen zugeklappt.

---

## Start

```powershell
cd "C:\Users\ManuelBiedermann\Desktop\Config2"
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

$env:LLM_API_KEY = "keera_sk_…"
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 7861
```

Browser: [http://127.0.0.1:7861](http://127.0.0.1:7861)

Ohne `LLM_API_KEY` wird lokal `Desktop\Hack\keera_key.txt` gelesen.

### Arbeitsablauf

1. Originalurteil laden  
2. **Stellen vorschlagen** (Mitte prüfen)  
3. **DE und FR schreiben**  
4. Texte rechts lesen  

---

## Projektstruktur

| Pfad | Inhalt |
|------|--------|
| `app/` | UI und API |
| `src/pipeline_v9.py` | Orchestrierung V9 |
| `src/extractor.py` … `verifier.py` | Pipeline-Komponenten |
| `src/pipeline.py` | frühere V8-Baseline (Vergleich) |
| `config/suva_v9.json` | produktive Konfiguration |
| `prompts/` | Systemprompts |
| `data/` | Train/Validierung, Referenzindex |
| `judgements/` | Originaltexte und HTML-Referenzen |
| `scripts/` | Index bauen, Evaluation |
| `tests/test_v9.py` | technische Tests |
| `docs/Architektur_V9.jpg` | dieses Architekturdiagramm |

---

## Befehle

```powershell
.\.venv\Scripts\python.exe scripts\build_reference_index.py
.\.venv\Scripts\python.exe -m unittest tests.test_v9 -v
.\.venv\Scripts\python.exe scripts\evaluate_pipeline.py
.\.venv\Scripts\python.exe scripts\compare_pipelines.py
```

Technische Details zu Datenverträgen und Evaluation: `docs/V9.md`.  
Historische V8-Baseline: `outputs/all55_eval_v1/SUMMARY.md`.
