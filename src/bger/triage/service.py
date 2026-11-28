"""
Triage service - the ONLY module that writes to the `triage` table.

Rules (from the project's Supabase rules):
  * Rows written by the triage function: decision_block = false.
  * Manual changes by a lawyer:          decision_block = true.
  * The triage function never overwrites a row with decision_block = true
    (manual decisions and the human reference data stay untouched).

The columns of `triage` are not extended by the web app. Who changed a decision manually
(and the optional comment) is stored in the separate web-app table `triage_manual`
(migrations/004_triage_manual.sql); without that table manual changes are stored without a name.
"""

import json
import logging
from pathlib import Path

from psycopg.types.json import Jsonb

from bger import db
from bger.triage import engine as triage_engine

log = logging.getLogger("triage")
CONFIG_FILE = Path(__file__).resolve().parents[2] / "config" / "triage_config.json"
MANUAL_TABLE = "triage_manual"

ENGINE_COLUMNS = [
    "relevance_decision", "relevance_score", "rules_version", "rule_score", "selected", "band",
    "reason", "hits", "explanation", "explanation_prompt", "char_count", "judge_count", "subject",
]
VALID_DECISIONS = {"relevant", "not_relevant", "review"}

DECISION_FIELDS = (
    "decision_id, docket_number, decision_date, court, chamber, language, title, legal_area, "
    "regeste, sachverhalt, erwaegungen, dispositiv, full_text, outcome"
)


def load_config() -> dict:
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def pending_ids(limit: int | None = None) -> list[str]:
    """Decisions that have no triage row yet (newest first)."""
    rows = db.query(
        "SELECT d.decision_id FROM decisions d LEFT JOIN triage t ON t.decision_id = d.decision_id "
        "WHERE t.decision_id IS NULL ORDER BY d.decision_date DESC NULLS LAST"
        + (" LIMIT %s" if limit else ""),
        (limit,) if limit else None,
    )
    return [r["decision_id"] for r in rows]


def analyse_one(decision_id: str, config: dict | None = None) -> dict | None:
    """Run the engine for one decision and store the result (unless the row is locked)."""
    d = db.query_one(f"SELECT {DECISION_FIELDS} FROM decisions WHERE decision_id = %s", (decision_id,))
    if not d:
        raise ValueError(f"Unknown decision {decision_id}")
    result = triage_engine.analyse(d, config or load_config())
    if not result:
        return None
    if result.get("relevance_decision") not in VALID_DECISIONS:
        raise ValueError(f"Engine returned invalid relevance_decision: {result.get('relevance_decision')!r}")

    values = {c: result.get(c) for c in ENGINE_COLUMNS if c in result}
    if isinstance(values.get("hits"), (list, dict)):
        values["hits"] = Jsonb(values["hits"])
    cols = list(values)
    written = db.execute(
        f"INSERT INTO triage (decision_id, decision_date, court, decision_block, updated_at, {', '.join(cols)}) "
        f"VALUES (%(decision_id)s, %(decision_date)s, %(court)s, false, now(), "
        f"{', '.join('%(' + c + ')s' for c in cols)}) "
        f"ON CONFLICT (decision_id) DO UPDATE SET "
        + ", ".join(f"{c} = EXCLUDED.{c}" for c in cols)
        + ", decision_block = false, updated_at = now() "
          "WHERE triage.decision_block IS NOT TRUE",   # never overwrite manual / reference decisions
        {**values, "decision_id": decision_id, "decision_date": d["decision_date"], "court": d["court"]},
    )
    return result if written else None


def run_backlog(progress=None, limit: int | None = None) -> dict:
    """Analyse every decision that has no triage row yet."""
    ids = pending_ids(limit)
    stats = {"pending": len(ids), "analysed": 0, "relevant": 0, "review": 0, "not_relevant": 0,
             "skipped": 0, "failed": 0, "relevant_ids": [], "not_connected": False}
    if not triage_engine.connected():
        stats["not_connected"] = True   # integration point not set yet (TRIAGE_ENGINE in .env)
        return stats
    config = load_config()
    for k, decision_id in enumerate(ids):
        if progress:
            progress(k, len(ids), f"Triage {decision_id}")
        try:
            result = analyse_one(decision_id, config)
            if result is None:
                stats["skipped"] += 1
                continue
            stats["analysed"] += 1
            stats[result["relevance_decision"]] += 1
            if result["relevance_decision"] == "relevant":
                stats["relevant_ids"].append(decision_id)
        except Exception as e:
            stats["failed"] += 1
            log.exception("Triage failed for %s: %s", decision_id, e)
    return stats


def set_manual(decision_id: str, relevant: bool, user: str, comment: str | None = None) -> dict:
    """Manual change by a lawyer: locks the row (decision_block = true); the user name and comment
    go to triage_manual (if that table exists)."""
    d = db.query_one("SELECT decision_date, court FROM decisions WHERE decision_id = %s", (decision_id,))
    if not d:
        raise ValueError(f"Unknown decision {decision_id}")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO triage (decision_id, decision_date, court, relevance_decision, relevance_score, "
            "decision_block, updated_at) VALUES (%(id)s, %(date)s, %(court)s, %(dec)s, %(score)s, true, now()) "
            "ON CONFLICT (decision_id) DO UPDATE SET relevance_decision = EXCLUDED.relevance_decision, "
            "relevance_score = EXCLUDED.relevance_score, decision_block = true, updated_at = now()",
            {"id": decision_id, "date": d["decision_date"], "court": d["court"],
             "dec": "relevant" if relevant else "not_relevant", "score": 100 if relevant else 0},
        )
        if db.has_table(MANUAL_TABLE):
            conn.execute(
                f"INSERT INTO {MANUAL_TABLE} (decision_id, decided_by, comment, changed_at) "
                "VALUES (%s, %s, %s, now()) ON CONFLICT (decision_id) DO UPDATE SET "
                "decided_by = EXCLUDED.decided_by, comment = EXCLUDED.comment, changed_at = now()",
                (decision_id, user, (comment or "").strip() or None),
            )
    return get(decision_id)


def get(decision_id: str) -> dict | None:
    """Triage row plus decided_by / manual_comment from triage_manual (None if not available)."""
    row = db.query_one("SELECT * FROM triage WHERE decision_id = %s", (decision_id,))
    if row is None:
        return None
    manual = None
    if row.get("decision_block") and db.has_table(MANUAL_TABLE):
        manual = db.query_one(f"SELECT decided_by, comment FROM {MANUAL_TABLE} WHERE decision_id = %s", (decision_id,))
    row["decided_by"] = manual["decided_by"] if manual else None
    row["manual_comment"] = manual["comment"] if manual else None
    row["manual"] = manual is not None
    if not row["decided_by"]:
        author = db.query_one(
            "SELECT author FROM summaries WHERE decision_id = %s AND coalesce(author, '') <> '' "
            "ORDER BY summary_block DESC NULLS LAST, updated_at DESC LIMIT 1",
            (decision_id,),
        )
        if author:
            row["decided_by"] = author["author"]
    # The colleagues' table renamed the engine columns. Keep the names the UI already reads.
    if row.get("relevance_score") is None:
        row["relevance_score"] = row.get("ranking_score")
    row["decision_block"] = bool(row.get("decision_block") or False)
    row["explanation"] = row.get("explanation") or row.get("classify_reason")
    row["reason"] = row.get("reason") or row.get("classify_reason")
    row["rules_version"] = row.get("rules_version") or row.get("classify_rules_version")
    if not row.get("hits") and row.get("classify_rules"):
        row["hits"] = row["classify_rules"]
    return row
