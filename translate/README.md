# Suva-Redaktion (Config2)

Aus einem Bundesgerichtsurteil entstehen zwei eigenständige Beiträge (DE und FR) über die V9-Pipeline: Stellen vorschlagen → gemeinsame Auswahl → Schreiben mit automatischer Nachkorrektur.

**Dokumentation mit Architekturdiagramm:** [docs/Dokumentation.md](docs/Dokumentation.md)

![Architektur V9](docs/Architektur_V9.jpg)

## Start

```powershell
cd "translate (from repo root: cd translate)"
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

$env:LLM_API_KEY = "keera_sk_…"
# optional: $env:LLM_NAME = "apertus-v1-5-8b"

.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 7861
```

Browser: http://127.0.0.1:7861

Ohne `LLM_API_KEY` wird lokal `Desktop\Hack\keera_key.txt` gelesen (nicht ins Repo legen).

## Projektstruktur

| Pfad | Inhalt |
|------|--------|
| `app/` | Oberfläche und API |
| `src/` | V9-Pipeline (+ V8 in `pipeline.py` als Baseline) |
| `config/suva_v9.json` | produktive V9-Konfiguration |
| `config/glossary.json` | Glossar (UVV ↔ OLAA) |
| `prompts/` | Writer-, Selector-, Verifier-Prompts |
| `data/` | Train/Validierung, Referenzindex |
| `judgements/` | Originalurteile und HTML-Referenzen (in `suvanureo/translate` über `../judgements`) |
| `scripts/` | Referenzindex bauen, lokale Evaluation |
| `tests/` | technische Tests |
| `docs/Dokumentation.md` | Projektdokumentation inkl. Diagramm |
| `docs/V9.md` | technische Verträge und Evaluation |

## Nützliche Befehle

```powershell
.\.venv\Scripts\python.exe scripts\build_reference_index.py
.\.venv\Scripts\python.exe -m unittest tests.test_v9 -v
.\.venv\Scripts\python.exe scripts\evaluate_pipeline.py
.\.venv\Scripts\python.exe scripts\compare_pipelines.py
```

Historische V8-Baseline: `outputs/all55_eval_v1/SUMMARY.md`.

