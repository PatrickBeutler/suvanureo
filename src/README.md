# BGer Radar — where the code lives

Run the app from the `src` directory:

```
python -m bger.web.server
```

From the repo root, `python src/server.py` starts the same process. The UI is at http://127.0.0.1:8000.

| Path | What it is |
| --- | --- |
| `static/` | The single-page UI: dashboard, browser, viewer, settings |
| `config/` | JSON settings for the engines, plus the glossary and the validation-case list |
| `bger/web/` | HTTP routes (`server.py`), reads (`queries.py`), writes and jobs (`workflows.py`) |
| `bger/db.py` | Postgres connection pool |
| `bger/schema_sketch.sql` | Table sketch. The live database is Supabase; do not apply this file there |
| `scripts/delete_out_of_range.sql` | One-off delete for decisions outside the kept date range. Run by hand in the SQL editor |
| `bger/jobs.py` | One background job at a time (sync, relevance, summaries) |
| `bger/datacollection/` | Collect decisions from OpenCaseLaw and store them. `worker.py` runs that every day at 08:00 |
| `bger/triage/` | Relevance analysis: the engine contract and the code that writes the `triage` table |
| `bger/summary/` | Summaries: the engine contract, storage, and the form A/B/C writer (`form/`) |
| `bger/llm/` | Apertus client, the loader for `SUMMARY_ENGINE` / `TRIAGE_ENGINE`, and the assistant |

The summary writer is selected in `.env`:

```
SUMMARY_ENGINE=bger.summary.form:summarise
```
