"""
Triage service - the only module that writes the model label on `triage`.

The dashboard status is relevance_decision: relevant, not_relevant, or review.
classify_label is the model field and uses irrelevant instead of not_relevant.
A row in triage_manual means a lawyer set the label; the model does not overwrite it.
ground_truth is the human reference label and is not the status shown on the dashboard.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from psycopg.types.json import Jsonb

from bger import db
from bger.triage import engine as triage_engine
from bger.triage.classify import classify_decision
from bger.triage.rules import GROUPS, SCOPES

log = logging.getLogger("triage")
CONFIG_FILE = Path(__file__).resolve().parents[2] / "config" / "triage_config.json"
TABLE = "triage"
MANUAL_TABLE = "triage_manual"
# The screen reads relevance_decision. Older rows may say "irrelevant".
LABEL_SQL = (
    "CASE t.relevance_decision WHEN 'irrelevant' THEN 'not_relevant' "
    "WHEN 'not_relevant' THEN 'not_relevant' ELSE t.relevance_decision END"
)

DECISION_FIELDS = (
    "decision_id, docket_number, decision_date, court, chamber, language, title, legal_area, "
    "regeste, sachverhalt, erwaegungen, dispositiv, full_text, rubrum, outcome"
)
CLASSIFY_FIELDS = (
    "classify_label", "classify_source", "classify_issue", "classify_reason",
    "classify_evidence", "classify_rules", "classify_model", "classify_prompt",
    "classify_error", "classify_rules_version",
)
_JSON_FIELDS = {"classify_evidence", "classify_rules"}


def _manual_lock_sql() -> str:
    """Do not overwrite a label a lawyer stored in triage_manual."""
    if not db.has_table(MANUAL_TABLE):
        return ""
    return (
        f" WHERE NOT EXISTS (SELECT 1 FROM {MANUAL_TABLE} m "
        f"WHERE m.decision_id = {TABLE}.decision_id)"
    )


def load_config() -> dict:
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def _write_config(config: dict) -> dict:
    CONFIG_FILE.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return config


def _clean_rules(rules: list) -> list[dict]:
    cleaned = []
    for rule in rules or []:
        group = rule.get("group") if rule.get("group") in GROUPS else "K"
        scope = rule.get("scope") if rule.get("scope") in SCOPES else "full_text"
        terms = [str(term).strip() for term in (rule.get("terms") or []) if str(term).strip()]
        cleaned.append({
            "group": group,
            "active": bool(rule.get("active", True)),
            "title": str(rule.get("title") or "").strip(),
            "description": str(rule.get("description") or "").strip(),
            "reason": str(rule.get("reason") or "").strip(),
            "scope": scope,
            "terms": terms,
        })
    return cleaned


def save_version(payload: dict) -> dict:
    """Store the editor contents as a new version and make it the active one."""
    config = load_config()
    versions = list(config.get("versions") or [])
    used = {str(version.get("id")) for version in versions}
    number = 1
    while str(number) in used:
        number += 1
    model = payload.get("model") if payload.get("model") in ("8b", "70b") else "8b"
    version = {
        "id": str(number),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "prompt": str(payload.get("prompt") or ""),
        "rules": _clean_rules(payload.get("rules") or []),
    }
    versions.append(version)
    return _write_config({"active": version["id"], "versions": versions})


def activate_version(version_id: str) -> dict:
    config = load_config()
    if not any(str(version.get("id")) == str(version_id) for version in config.get("versions") or []):
        raise ValueError(f"Unknown triage version {version_id}")
    config["active"] = str(version_id)
    return _write_config(config)


def pending_ids(limit: int | None = None) -> list[str]:
    """Decisions that have no triage row yet (newest first)."""
    rows = db.query(
        f"SELECT d.decision_id FROM decisions d LEFT JOIN {TABLE} t ON t.decision_id = d.decision_id "
        "WHERE t.decision_id IS NULL ORDER BY d.decision_date DESC NULLS LAST"
        + (" LIMIT %s" if limit else ""),
        (limit,) if limit else None,
    )
    return [r["decision_id"] for r in rows]


def analyse_one(decision_id: str, config: dict | None = None) -> dict | None:
    """Run the built-in triage for one decision and store the classify fields.

    relevance_decision receives the status, decision_block is cleared, and
    classify_reason stores the explanation. ranking_score is cleared.
    ground_truth stays untouched. A lawyer lock in triage_manual is not overwritten.
    """
    d = db.query_one(f"SELECT {DECISION_FIELDS} FROM decisions WHERE decision_id = %s", (decision_id,))
    if not d:
        raise ValueError(f"Unknown decision {decision_id}")
    result = classify_decision(d, config or load_config())
    if result.get("classify_label") not in ("relevant", "review", "irrelevant"):
        raise ValueError(f"Invalid classify_label: {result.get('classify_label')!r}")
    values = {}
    for key in CLASSIFY_FIELDS:
        value = result.get(key)
        values[key] = Jsonb(value or []) if key in _JSON_FIELDS else (value or None)
    columns = ", ".join(CLASSIFY_FIELDS)
    placeholders = ", ".join(f"%({key})s" for key in CLASSIFY_FIELDS)
    assignments = ", ".join(f"{key} = EXCLUDED.{key}" for key in CLASSIFY_FIELDS)
    shown = "not_relevant" if result["classify_label"] == "irrelevant" else result["classify_label"]
    written = db.execute(
        f"INSERT INTO {TABLE} (decision_id, updated_at, relevance_decision, decision_block, {columns}) "
        f"VALUES (%(decision_id)s, now(), %(relevance_decision)s, false, {placeholders}) "
        f"ON CONFLICT (decision_id) DO UPDATE SET {assignments}, "
        f"relevance_decision = EXCLUDED.relevance_decision, decision_block = false, "
        f"ranking_score = NULL, updated_at = now()"
        + _manual_lock_sql(),
        {**values, "decision_id": decision_id, "relevance_decision": shown},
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
            label = result.get("classify_label")
            if label == "irrelevant":
                label = "not_relevant"
            if label in ("relevant", "review", "not_relevant"):
                stats[label] += 1
            if label == "relevant":
                stats["relevant_ids"].append(decision_id)
        except Exception as e:
            stats["failed"] += 1
            log.exception("Triage failed for %s: %s", decision_id, e)
    return stats


def set_manual(decision_id: str, relevant: bool, user: str, comment: str | None = None) -> dict:
    """Manual change by a lawyer. The status goes to relevance_decision; the name and comment go to triage_manual."""
    d = db.query_one("SELECT 1 AS ok FROM decisions WHERE decision_id = %s", (decision_id,))
    if not d:
        raise ValueError(f"Unknown decision {decision_id}")
    shown = "relevant" if relevant else "not_relevant"
    label = "relevant" if relevant else "irrelevant"
    with db.transaction() as conn:
        conn.execute(
            f"INSERT INTO {TABLE} (decision_id, relevance_decision, classify_label, updated_at) "
            "VALUES (%(id)s, %(shown)s, %(label)s, now()) "
            "ON CONFLICT (decision_id) DO UPDATE SET "
            "relevance_decision = EXCLUDED.relevance_decision, "
            "classify_label = EXCLUDED.classify_label, updated_at = now()",
            {"id": decision_id, "shown": shown, "label": label},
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
    row = db.query_one(f"SELECT * FROM {TABLE} WHERE decision_id = %s", (decision_id,))
    if row is None:
        return None
    label = row.get("relevance_decision")
    row["relevance_decision"] = "not_relevant" if label == "irrelevant" else label
    row["relevance_score"] = row.get("ranking_score")
    manual = None
    if db.has_table(MANUAL_TABLE):
        manual = db.query_one(f"SELECT decided_by, comment FROM {MANUAL_TABLE} WHERE decision_id = %s", (decision_id,))
    row["decided_by"] = manual["decided_by"] if manual else None
    row["manual_comment"] = manual["comment"] if manual else None
    row["manual"] = manual is not None
    row["decision_block"] = manual is not None
    row["explanation"] = row.get("classify_reason")
    row["reason"] = row.get("classify_reason")
    row["rules_version"] = row.get("classify_rules_version")
    row["hits"] = row.get("classify_rules") or []
    return row
