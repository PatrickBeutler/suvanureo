# translate — Suva DE/FR Summary Pipeline

Manuel’s Config2 pipeline: redaktionelle Selektion → unified Suva-Beitrag → parallele DE/FR-Zusammenfassung (Apertus).

## Layout

```
translate/
  app/           FastAPI + UI (http://127.0.0.1:7861)
  src/           Pipeline, LLM, HTML-Parse
  config/        suva_zusammenfassung.json
  data/          Train/Holdout-Index (form-guess / all55)
  scripts/       Eval & Index-Hilfen
  outputs/       Eval-Summaries (leicht)
```

Urteile liegen im Repo-Root unter `../judgements/` (nicht doppelt versioniert).

## Run

```bash
cd translate
python -m venv .venv
# Windows: .\.venv\Scripts\activate
pip install -r requirements.txt

# Env (Keera / Apertus):
#   LLM_BASE_URL, LLM_API_KEY, LLM_NAME

uvicorn app.main:app --host 127.0.0.1 --port 7861
```

## Eval (55 Fälle)

```bash
python scripts/eval_train45.py --index data/all55_form_guess.json --out outputs/all55_eval_v1
```

Siehe `outputs/all55_eval_v1/SUMMARY.md`.
