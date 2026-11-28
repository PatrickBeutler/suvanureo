"""Read queries shared by the web API and the chatbot. Writes live in workflows.py."""

from bger import db
from bger.summary.form.classify import classify_decision
from bger.summary import service as summary_service
from bger.triage import service as triage_service

STATUS_SQL = (
    f"CASE WHEN ({triage_service.LABEL_SQL}) = 'relevant' THEN 'relevant' "
    f"WHEN ({triage_service.LABEL_SQL}) = 'not_relevant' THEN 'not_relevant' ELSE 'review' END"
)
STATUS_FILTERS = {
    "relevant": f"({triage_service.LABEL_SQL}) = 'relevant'",
    "not_relevant": f"({triage_service.LABEL_SQL}) = 'not_relevant'",
    "review": f"coalesce({triage_service.LABEL_SQL}, 'review') NOT IN ('relevant', 'not_relevant')",
    "relevant_review": f"coalesce({triage_service.LABEL_SQL}, 'review') <> 'not_relevant'",
    "pending": "t.decision_id IS NULL",
    "open": f"coalesce({triage_service.LABEL_SQL}, 'review') NOT IN ('relevant', 'not_relevant')",
    "manual": "m.decision_id IS NOT NULL",
}
SORTS = {
    "date": "d.decision_date", "published": "d.publication_date", "docket": "d.docket_number",
    "score": "t.ranking_score", "chamber": "d.chamber", "status": STATUS_SQL,
}


def meta() -> dict:
    r = db.query_one(
        "SELECT count(*) AS total, min(decision_date) AS first_date, max(decision_date) AS last_date, "
        "max(creation_date) AS last_import FROM decisions")
    return r or {}


def _status_clause(status) -> str | None:
    """One status, or several comma-separated statuses combined with OR."""
    keys = [s.strip() for s in str(status or "").split(",") if s.strip()]
    parts = [STATUS_FILTERS[k] for k in keys if k in STATUS_FILTERS]
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"


def _where(f: dict) -> tuple[str, dict]:
    clauses, p = ["d.decision_date BETWEEN %(from)s::date AND %(to)s::date"], {
        "from": f.get("from") or "1900-01-01", "to": f.get("to") or "2999-12-31"}
    status_sql = _status_clause(f.get("status"))
    if status_sql:
        clauses.append(status_sql)
    if f.get("chamber"):
        clauses.append("coalesce(d.chamber, '–') = %(chamber)s")
        p["chamber"] = f["chamber"]
    if f.get("dlang") in ("de", "fr", "it"):
        clauses.append("d.language = %(dlang)s")
        p["dlang"] = f["dlang"]
    q = (f.get("q") or "").strip()
    if q:
        p["q"] = f"%{q}%"
        fields = ["d.docket_number", "d.title", "d.chamber", "d.regeste",
                  "s.short_description_de", "s.short_description_fr"]
        if f.get("fulltext"):
            fields.append("d.full_text")
        clauses.append("(" + " OR ".join(f"{x} ILIKE %(q)s" for x in fields) + ")")
    return " AND ".join(clauses), p


def _manual_join() -> str:
    """Join the web-app table triage_manual if it exists, else an empty stand-in."""
    if db.has_table(triage_service.MANUAL_TABLE):
        return f"LEFT JOIN {triage_service.MANUAL_TABLE} m ON m.decision_id = d.decision_id "
    return "LEFT JOIN (SELECT NULL::text AS decision_id, NULL::text AS decided_by) m ON false "


_FROM_BASE = (
    f"FROM decisions d LEFT JOIN {triage_service.TABLE} t ON t.decision_id = d.decision_id "
    "LEFT JOIN LATERAL (SELECT short_description_de, short_description_fr, summary_block, author "
    "  FROM summaries x WHERE x.decision_id = d.decision_id "
    "  ORDER BY x.summary_block DESC NULLS LAST, x.updated_at DESC LIMIT 1) s ON true "
)


def _from() -> str:
    return _FROM_BASE + _manual_join()


def stats(f: dict) -> dict:
    base = {k: v for k, v in f.items() if k != "status"}
    where, p = _where(base)
    counts = db.query_one(
        f"SELECT count(*) AS total, "
        f"count(*) FILTER (WHERE {STATUS_FILTERS['relevant']}) AS relevant, "
        f"count(*) FILTER (WHERE {STATUS_FILTERS['not_relevant']}) AS not_relevant, "
        f"count(*) FILTER (WHERE {STATUS_FILTERS['review']}) AS review, "
        f"count(*) FILTER (WHERE {STATUS_FILTERS['pending']}) AS pending, "
        f"count(*) FILTER (WHERE {STATUS_FILTERS['manual']}) AS manual, "
        f"count(*) FILTER (WHERE ({triage_service.LABEL_SQL}) = 'relevant' AND s.short_description_de IS NOT NULL) AS summarised, "
        f"count(*) FILTER (WHERE d.creation_date > now() - interval '24 hours') AS imported_24h "
        f"{_from()} WHERE {where}", p)
    chambers = db.query(
        f"SELECT coalesce(d.chamber, '–') AS chamber, "
        f"count(*) FILTER (WHERE {STATUS_FILTERS['relevant']}) AS relevant, count(*) AS total {_from()} "
        f"WHERE {where} GROUP BY 1 ORDER BY 2 DESC, 3 DESC, 1 LIMIT 15", p)
    weekly = db.query(
        f"SELECT date_trunc('week', d.decision_date)::date AS week, count(*) AS total, "
        f"count(*) FILTER (WHERE {STATUS_FILTERS['relevant']}) AS relevant {_from()} "
        f"WHERE {where} GROUP BY 1 ORDER BY 1", p)
    return {**counts, "by_chamber": chambers, "weekly": weekly}


def list_decisions(f: dict) -> dict:
    where, p = _where(f)
    sort = SORTS.get(f.get("sort"), SORTS["date"])
    direction = "ASC" if f.get("dir") == "asc" else "DESC"
    p["limit"] = max(1, min(int(f.get("limit") or 50), 200))
    p["offset"] = max(0, int(f.get("offset") or 0))
    rows = db.query(
        f"SELECT d.decision_id, d.docket_number, d.decision_date, d.publication_date, d.chamber, "
        f"d.title, d.language, d.creation_date, "
        f"t.ranking_score AS relevance_score, ({triage_service.LABEL_SQL}) AS relevance_decision, "
        f"(m.decision_id IS NOT NULL) AS decision_block, "
        f"coalesce(m.decided_by, s.author) AS decided_by, {STATUS_SQL} AS status, "
        f"s.short_description_de, s.short_description_fr, "
        f"s.summary_block {_from()} WHERE {where} "
        f"ORDER BY {sort} {direction} NULLS LAST, d.docket_number LIMIT %(limit)s OFFSET %(offset)s", p)
    total = db.query_one(f"SELECT count(*) AS n {_from()} WHERE {where}", p)["n"]
    return {"rows": rows, "total": total}


def resolve(ref: str) -> str | None:
    """decision_id or docket number (e.g. '5A_759/2026') -> decision_id."""
    ref = (ref or "").strip()
    r = db.query_one(
        "SELECT decision_id FROM decisions WHERE decision_id = %s OR docket_number = %s "
        "OR citation_string_de = %s ORDER BY decision_date DESC LIMIT 1", (ref, ref, ref))
    return r["decision_id"] if r else None


def decision_detail(decision_id: str) -> dict | None:
    d = db.query_one(
        "SELECT decision_id, docket_number, docket_number_2, court, court_name, decision_date, "
        "publication_date, language, chamber, branch, legal_area, proceeding_type, outcome, title, "
        "appealed_court_raw, appealed_date, appealed_docket, marked_for_publication, is_leading_case, "
        "regeste, abstract_de, abstract_fr, rubrum, sachverhalt, erwaegungen, dispositiv, dispositiv_orders, "
        "full_text, citation_string_de, citation_string_fr, canonical_url, source_url, pdf_url, creation_date "
        "FROM decisions WHERE decision_id = %s", (decision_id,))
    if not d:
        return None
    d["considerations"] = db.query(
        "SELECT position, e_number, parent_e_number, depth, text FROM considerations "
        "WHERE decision_id = %s ORDER BY position", (decision_id,))
    d["citations"] = db.query(
        "SELECT c.cited_ref, c.cited_decision_id, x.docket_number AS cited_docket FROM citations c "
        "LEFT JOIN decisions x ON x.decision_id = c.cited_decision_id "
        "WHERE c.decision_id = %s ORDER BY c.cited_ref", (decision_id,))
    d["triage"] = triage_service.get(decision_id)
    d["summaries"] = summary_service.for_decision(decision_id)
    judged = classify_decision(d)
    d["summary_form"] = {"form": judged["form"], "confidence": judged["confidence"], "reason": judged["reason"]}
    return d
