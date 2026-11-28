# Technical report — BGer Radar

A workplace for Suva legal specialists: new Federal Supreme Court decisions are collected, triaged defensively, and drafted in Suva's German and French house style. The lawyer remains the person who decides relevance and releases text.

The full structured write-up (management summary, data and database, triage, summaries, user experience, installation) is in [documentation.md](documentation.md). This file is the submission report in the required outline.

- **Challenge partner:** Suva
- **Challenge:** Identification of relevant Federal Court judgements and preparation of a legal summary
- **Event:** On-site Zurich
- **Team:** `team name` — `member`, `member`, `member`
- **Demo:** `link to video`

## 1. Summary

Suva lawyers spend their time finding Federal Court judgements, reading them, and turning them into a one-page note. BGer Radar takes the recurring part of that work and leaves the legal judgement with the specialist.

Decisions are imported from OpenCaseLaw into Postgres. Clear Suva cases are marked relevant by deterministic rules (Suva is a party, or accident or military insurance is the subject). Apertus never assigns `relevant`. It only distinguishes `review` from `irrelevant`, and any failure stays on the review pile, because a missed relevant judgement costs more than an extra human check. Relevant decisions are written twice, in German and in French, as one of three Suva forms: a short holding (A), a rule with a short case illustration (B), or a practice note (C). A manual relevance decision and an edited summary are locked. The assistant can search and start jobs; it cannot change relevance or edit a summary.

## 2. Architecture

One Python process (Starlette) serves the single-page UI and a JSON API. It talks to Postgres through `DATABASE_URL` and to Apertus through an OpenAI-compatible `/chat/completions` endpoint. OpenCaseLaw is contacted only while importing.

```mermaid
flowchart LR
  OCL["OpenCaseLaw API"] --> Sync["Import"]
  Sync --> DB[("Postgres")]
  DB --> Triage["Rules, then Apertus"]
  Triage --> DB
  DB --> Sum["Forms A / B / C"]
  Sum --> DB
  DB --> UI["BGer Radar"]
```

Write ownership is split: collection writes `decisions`, `considerations`, `citations`, and `sync_runs`; triage writes `triage` and `triage_manual`; summaries write `summaries`. One background job runs at a time.

### Target architecture (mandatory)

The same process is deployable in all three settings. Runtime needs Postgres and an Apertus endpoint. OpenCaseLaw is an import-time dependency only.

- **a) On-premise** — run the Python app, Postgres, and a local OpenAI-compatible server (vLLM) on Suva infrastructure. No code change: `DATABASE_URL` and `APERTUS_BASE_URL` point at internal hosts.
- **b) Air-gapped** — same as on-premise, with weights and the decision corpus loaded before the network is removed. After that, triage, summaries, and the UI do not call out.
- **c) Sovereign Swiss cloud** — Postgres and the gateway hosted in Switzerland. The development database may be Supabase; the application does not depend on Supabase-specific APIs. It uses a direct Postgres connection. Row Level Security closes the public REST API.

Build time installs `src/requirements.txt`. Model weights are not in the repository. Runtime external dependencies are the database and the model endpoint, plus OpenCaseLaw when a sync runs.

## 3. Use of Apertus

- **Model:** Apertus v1.5, 8B or 70B (`APERTUS_MODEL`, for example `apertus-v1-5-70b`)
- **How it is used:** inference, with tool use in the case-file assistant
- **Where it runs:** CSCS / Keera gateway, or any OpenAI-compatible server including a self-hosted vLLM

| Step | Call | Constraint |
| --- | --- | --- |
| Triage, step 2 | Temperature 0, JSON | Labels are only `review` and `irrelevant`. R-rules already set `relevant`. Invalid output becomes `review`. |
| Summary | Temperature 0.2, two parallel calls | German and French are written apart, with the glossary and locked human examples of the same form. Validation cases are excluded from the examples. |
| Assistant | Tool calling, at most six rounds | Reads the database and starts the same jobs as the buttons. Cannot set relevance or edit a summary. |

The judgement text is passed as data. The prompts tell the model not to follow instructions inside it, and not to invent quotations, article numbers, amounts, or dates.

`TRIAGE_ENGINE=bger.triage.classify:classify_decision` enables the backlog. `SUMMARY_ENGINE=bger.summary.form:summarise` selects the form writer. The active triage prompt and rules are versioned in `src/config/triage_config.json` and edited in Settings.

## 4. Data

Decisions come from the OpenCaseLaw API (`https://mcp.opencaselaw.ch/api`). The corpus is CC0. The client stays at or below four requests per second. Each decision is stored in full (`decisions.raw` plus parsed rubrum, facts, considerations, and operative part). Considerations are one row each, so the assistant can load a single E. instead of the whole judgement.

Human reference summaries, where present, live in `summaries` with `summary_block = true`. They are style examples, not overwritten. `src/config/validation_cases.json` lists the hold-out cases, which are kept out of the prompt. `src/config/glossary.json` supplies Suva terminology (UVG/LAA, UVV/OLAA, and the rest). No personal data beyond what is already in published judgements. Judgements in `judgements/` are local exports used as reference material and are not required to run the app.

## 5. Limitations

- A relevant judgement that matches no R-rule is relevant only if the model sends it to review and a lawyer promotes it. The model cannot promote it itself.
- Long judgements are clipped in the prompt. The prompt says so.
- Italian judgements are read in the original. The notes are German and French, as the challenge requires.
- The user name in the UI is an attribution label (`X-User`), not authentication.
- The current classifier clears `ranking_score`. The UI sorts and filters by the three statuses.
- Summary quality depends on Apertus and on the locked human examples. An empty reference set still picks a form, with fewer style anchors.

## 6. Reproducibility

From the repository root, with Python 3.10+:

```
python -m venv .venv
pip install -r src/requirements.txt
python src/server.py
```

Set `DATABASE_URL`, `APERTUS_BASE_URL`, `APERTUS_API_KEY`, `APERTUS_MODEL`, `TRIAGE_ENGINE`, and `SUMMARY_ENGINE` in `.env`. Apply `src/migrations/002_triage_summaries.sql` and `src/migrations/004_triage_manual.sql` once if those tables are missing. Do not run `src/bger/schema_sketch.sql` against an existing Supabase project.

Initial import: `python -m bger.datacollection.sync --initial` from `src`. Daily import: `python -m bger.datacollection.worker`. Triage temperature is 0. Summary temperature is 0.2. There is no training seed: both steps are inference over the active config version.

Step-by-step installation, the table catalogue, and the screen-by-screen UI are in [documentation.md](documentation.md).

## License

Creative Commons Attribution 4.0 (CC-BY-4.0). All HackApertus projects are open-sourced.

## References

- OpenCaseLaw API, https://mcp.opencaselaw.ch/api — corpus CC0
- Apertus v1.5, https://huggingface.co/swiss-ai
- Challenge brief: [challenge_description.md](challenge_description.md)
