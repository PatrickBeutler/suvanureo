"""
Import Swiss Federal Supreme Court (BGer) decisions from OpenCaseLaw into the
tables decisions, considerations, citations and sync_runs (see schema_sketch.sql).

Plain, deterministic code - no AI model needed.

Two modes:
  python sync.py --initial          # initial load: every decision DECIDED between
                                    #   MIN_DECISION_DATE and MAX_DECISION_DATE
  python sync.py                    # daily: decisions PUBLISHED in the last 3 days
                                    #        (only those decided within the date range)
Options:
  --days N          daily mode: look back N days of publications (default 3)
  --since DATE      daily mode: publications since DATE (YYYY-MM-DD)
  --limit N         import at most N new decisions (for a first test)
  --refresh         re-download decisions that are already stored
  --dry-run         only list what would be imported, write nothing

Per decision: GET /api/decisions/{id} -> store all fields + raw JSON, split the full text
into rubrum / Sachverhalt / Erwägungen / Dispositiv (parse.py), store each consideration
and each cited decision. Each decision is saved in its own transaction, so an
interrupted run (Ctrl+C, crash) simply continues where it stopped when run again.

Env:
  DATABASE_URL        Postgres connection string (Supabase Session pooler or self-hosted)
  MIN_DECISION_DATE   first decision date to import, default 2025-08-01
  MAX_DECISION_DATE   last decision date to import, default 2026-06-30 (empty = no end)
  OCL_COURT           default bger
  OCL_API_BASE        default https://mcp.opencaselaw.ch/api

Data: OpenCaseLaw corpus is CC0 (public domain). We keep to <= 4 requests/second
(OpenCaseLaw asks for <= 5).
"""

import argparse
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import psycopg
import requests
from psycopg.types.json import Jsonb

from bger.datacollection.parse import parse_decision
from bger.triage.service import TABLE as TRIAGE_TABLE

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

API_BASE = os.environ.get("OCL_API_BASE", "https://mcp.opencaselaw.ch/api").rstrip("/")
COURT = os.environ.get("OCL_COURT", "bger")
MIN_DECISION_DATE = date.fromisoformat(os.environ.get("MIN_DECISION_DATE", "2025-08-01"))
_max = os.environ.get("MAX_DECISION_DATE", "2026-06-30").strip()
MAX_DECISION_DATE = date.fromisoformat(_max) if _max else None
PAGE_SIZE = 1000
REQUEST_PAUSE = 0.25  # seconds between requests -> max 4 req/s
MAX_PAGES = 100
RETRIES = 4
SUPABASE_FREE_LIMIT_MB = 500

log = logging.getLogger("bger-sync")
_session = requests.Session()
_session.headers["User-Agent"] = "hack-apertus-bger-sync/0.2"


# ---------- OpenCaseLaw API ----------
def _get_json(path: str, params: dict | None = None) -> dict:
    """GET with polite pacing and retries on rate limits / server / network errors."""
    url = f"{API_BASE}{path}"
    for attempt in range(1, RETRIES + 1):
        try:
            resp = _session.get(url, params=params, timeout=60)
            transient = resp.status_code == 429 or resp.status_code >= 500
            if not transient:
                resp.raise_for_status()  # other 4xx: fail immediately
                return resp.json()
            error = f"HTTP {resp.status_code}"
        except (requests.ConnectionError, requests.Timeout) as e:
            error = type(e).__name__
        finally:
            time.sleep(REQUEST_PAUSE)
        if attempt == RETRIES:
            raise RuntimeError(f"{url} failed after {RETRIES} attempts ({error})")
        wait = 5 * attempt
        log.warning("%s -> %s, retrying in %ss", url, error, wait)
        time.sleep(wait)
    raise AssertionError("unreachable")


def _paginate(params: dict):
    offset = 0
    for _ in range(MAX_PAGES):
        data = _get_json("/decisions", {**params, "limit": PAGE_SIZE, "offset": offset,
                                        "fields": "compact", "include_pinpoint": "false"})
        yield from data.get("results", [])
        if not data.get("has_more"):
            return
        offset = data["next_offset"]
    log.warning("Stopped after %s pages; narrow the date range.", MAX_PAGES)


def list_decided_between(since: date, until: date | None):
    """Initial load: all decisions decided in [since, until] (oldest first)."""
    params = {"court": COURT, "date_from": since.isoformat(), "sort": "date_asc"}
    if until:
        params["date_to"] = until.isoformat()
    return _paginate(params)


def list_published_since(since: date):
    """Daily: all decisions published since `since` (newest publications first)."""
    return _paginate({"court": COURT, "published_from": since.isoformat(), "sort": "published_desc"})


def fetch_decision(decision_id: str) -> dict:
    return _get_json(f"/decisions/{decision_id}")


# ---------- mapping API -> tables ----------
DECISION_COLUMNS = [
    "decision_id", "docket_number", "docket_number_2", "court", "court_name", "canton", "cli_ch",
    "decision_date", "publication_date", "date_is_estimated", "language",
    "chamber", "branch", "legal_area", "proceeding_type", "procedural_code", "decision_type",
    "outcome", "title", "appealed_court_raw", "appealed_date", "appealed_docket",
    "marked_for_publication", "is_leading_case", "regeste", "abstract_de", "abstract_fr", "abstract_it",
    "rubrum", "sachverhalt", "erwaegungen", "dispositiv", "dispositiv_orders",
    "full_text", "citation_string_de", "citation_string_fr", "citation_string_it",
    "canonical_url", "source_url", "pdf_url", "raw", "content_hash", "scraped_at",
]
# Fields copied 1:1 from the API response (the rest come from parsing or are derived)
API_FIELDS = [c for c in DECISION_COLUMNS if c not in (
    "rubrum", "sachverhalt", "erwaegungen", "dispositiv", "dispositiv_orders", "raw")]


def _date(value):
    """'2026-11-17' -> date; '', None or invalid -> None."""
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _cited_refs(d: dict) -> list[str]:
    """OpenCaseLaw sends cited_decisions as a JSON string; drop self-references."""
    refs = d.get("cited_decisions") or []
    if isinstance(refs, str):
        try:
            refs = json.loads(refs)
        except json.JSONDecodeError:
            refs = []
    own = {d.get("docket_number"), d.get("docket_number_2"), d.get("citation_string_de"),
           *(d.get("joined_dockets") or [])}
    seen, out = set(), []
    for r in refs:
        r = str(r).strip()
        if r and r not in own and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def build_records(d: dict) -> tuple[dict, list[dict], list[str]]:
    """API decision -> (decisions row, considerations rows, cited refs)."""
    parsed = parse_decision(d.get("full_text") or "", lenient=d.get("court") == "bge")
    row = {c: d.get(c) for c in API_FIELDS}
    for c in ("decision_date", "publication_date", "appealed_date"):
        row[c] = _date(row[c])
    row["court"] = row["court"] or COURT
    row.update({k: parsed[k] for k in ("rubrum", "sachverhalt", "erwaegungen", "dispositiv")})
    row["dispositiv_orders"] = parsed["dispositiv_orders"] or None
    # Full API response; full_text is left out because it has its own column (saves space)
    row["raw"] = Jsonb({k: v for k, v in d.items() if k != "full_text"})
    return row, parsed["considerations"], _cited_refs(d)


# ---------- database ----------
_UPSERT_SQL = (
    f"INSERT INTO decisions ({', '.join(DECISION_COLUMNS)}) "
    f"VALUES ({', '.join('%(' + c + ')s' for c in DECISION_COLUMNS)}) "
    "ON CONFLICT (decision_id) DO UPDATE SET "
    + ", ".join(f"{c} = EXCLUDED.{c}" for c in DECISION_COLUMNS if c != "decision_id")
    + ", updated_at = now()"
)


def save_decision(conn, row: dict, considerations: list[dict], refs: list[str]):
    """Upsert one decision and replace its considerations and citations (one transaction)."""
    with conn.transaction():
        conn.execute(_UPSERT_SQL, row)
        conn.execute("DELETE FROM considerations WHERE decision_id = %s", (row["decision_id"],))
        conn.execute("DELETE FROM citations WHERE decision_id = %s", (row["decision_id"],))
        with conn.cursor() as cur:
            if considerations:
                cur.executemany(
                    "INSERT INTO considerations (decision_id, position, e_number, parent_e_number, depth, text) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    [(row["decision_id"], c["position"], c["e_number"], c["parent_e_number"],
                      c["depth"], c["text"]) for c in considerations],
                )
            if refs:
                cur.executemany(
                    "INSERT INTO citations (decision_id, cited_ref) VALUES (%s, %s) "
                    "ON CONFLICT (decision_id, cited_ref) DO NOTHING",
                    [(row["decision_id"], r) for r in refs],
                )
        conn.execute(
            f"INSERT INTO {TRIAGE_TABLE} (decision_id, relevance_decision, classify_label, updated_at) "
            "SELECT decision_id, 'review', 'review', now() FROM decisions WHERE decision_id = %s "
            "ON CONFLICT (decision_id) DO NOTHING",
            (row["decision_id"],),
        )


def existing_ids(conn, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    rows = conn.execute("SELECT decision_id FROM decisions WHERE decision_id = ANY(%s)", (ids,)).fetchall()
    return {r[0] for r in rows}


def link_citations(conn) -> int:
    """Fill citations.cited_decision_id where the cited decision is in our table."""
    n = 0
    for column in ("docket_number", "citation_string_de"):
        n += conn.execute(
            f"UPDATE citations c SET cited_decision_id = d.decision_id FROM decisions d "
            f"WHERE c.cited_decision_id IS NULL AND d.{column} = c.cited_ref"
        ).rowcount
    return n


def database_size_mb(conn) -> float:
    return conn.execute("SELECT pg_database_size(current_database())").fetchone()[0] / 1024 / 1024


def sync_newest(n: int = 5, database_url: str | None = None, progress=None) -> dict:
    """Web app "Sync" button: import the next `n` decisions that are not yet stored and were
    decided on or after the latest decision_date in the database (oldest of those first).
    MAX_DECISION_DATE is deliberately not applied here: the button extends the data forward."""
    stats = {"mode": "newest", "since": None, "found": 0, "imported": 0, "failed": 0, "imported_ids": []}
    with psycopg.connect(database_url or os.environ["DATABASE_URL"], autocommit=True) as conn:
        latest = _date(conn.execute("SELECT max(decision_date) FROM decisions").fetchone()[0])
        since = latest or MIN_DECISION_DATE
        stats["since"] = since.isoformat()
        run_id = conn.execute("INSERT INTO sync_runs (since) VALUES (%s) RETURNING id", (since,)).fetchone()[0]
        error = None
        try:
            todo, batch = [], []

            def take_new(items):
                ids = [i["decision_id"] for i in items]
                known = existing_ids(conn, ids)
                return [i for i in ids if i not in known]

            for item in list_decided_between(since, None):
                if item.get("is_canonical") is False or not item.get("decision_id"):
                    continue
                batch.append(item)
                if len(batch) >= 100:
                    todo += take_new(batch)
                    batch = []
                    if len(todo) >= n:
                        break
            if batch and len(todo) < n:
                todo += take_new(batch)
            todo = list(dict.fromkeys(todo))[:n]
            stats["found"] = len(todo)
            log.info("Sync newest: %s new decisions decided since %s", len(todo), since)

            for k, decision_id in enumerate(todo, 1):
                if progress:
                    progress(k - 1, len(todo), f"Import {decision_id}")
                try:
                    row, considerations, refs = build_records(fetch_decision(decision_id))
                    save_decision(conn, row, considerations, refs)
                    stats["imported"] += 1
                    stats["imported_ids"].append(decision_id)
                except Exception as e:
                    stats["failed"] += 1
                    log.error("Failed %s: %s", decision_id, e)
            link_citations(conn)
        except Exception as e:
            error = str(e)
            raise
        finally:
            conn.execute(
                "UPDATE sync_runs SET finished_at = %s, found = %s, imported = %s, updated = 0, "
                "skipped = 0, failed = %s, error = %s WHERE id = %s",
                (datetime.now(timezone.utc), stats["found"], stats["imported"], stats["failed"], error, run_id),
            )
    return stats


# ---------- main ----------
def run_sync(
    initial: bool = False,
    days: int = 3,
    since: date | None = None,
    limit: int | None = None,
    refresh: bool = False,
    dry_run: bool = False,
    database_url: str | None = None,
) -> dict:
    """Run one import. Returns counts."""
    if initial:
        since = MIN_DECISION_DATE
        listing = list_decided_between(since, MAX_DECISION_DATE)
    else:
        since = since or (date.today() - timedelta(days=days))
        listing = list_published_since(since)
    stats = {"mode": "initial" if initial else "daily", "since": since.isoformat(), "found": 0,
             "new": 0, "imported": 0, "updated": 0, "skipped": 0, "out_of_scope": 0, "failed": 0,
             "no_considerations": 0, "db_size_mb": None}

    with psycopg.connect(database_url or os.environ["DATABASE_URL"], autocommit=True) as conn:
        run_id = None
        if not dry_run:
            run_id = conn.execute("INSERT INTO sync_runs (since) VALUES (%s) RETURNING id", (since,)).fetchone()[0]
        error = None
        try:
            listed = {}
            for item in listing:
                if item.get("is_canonical") is False or not item.get("decision_id"):
                    continue  # duplicates / incomplete records
                decided = _date(item.get("decision_date"))
                if decided and (decided < MIN_DECISION_DATE or (MAX_DECISION_DATE and decided > MAX_DECISION_DATE)):
                    stats["out_of_scope"] += 1  # decided outside our date range
                    continue
                listed.setdefault(item["decision_id"], item)
            stats["found"] = len(listed)
            log.info("OpenCaseLaw: %s decisions in scope (%s mode, since %s)", len(listed), stats["mode"], since)

            known = existing_ids(conn, list(listed))
            todo = list(listed) if refresh else [i for i in listed if i not in known]
            if limit:
                todo = todo[:limit]
            stats["skipped"] = len(listed) - len(todo)
            stats["new"] = len([i for i in todo if i not in known])
            eta = len(todo) * (REQUEST_PAUSE + 0.1) / 60
            log.info("%s already stored, %s to download (about %.0f min)", len(known), len(todo), eta)

            for n, decision_id in enumerate(todo, 1):
                if dry_run:
                    log.info("[dry-run] %s", listed[decision_id].get("docket_number"))
                    continue
                try:
                    row, considerations, refs = build_records(fetch_decision(decision_id))
                    save_decision(conn, row, considerations, refs)
                    stats["updated" if decision_id in known else "imported"] += 1
                    if row["erwaegungen"] and not considerations:
                        stats["no_considerations"] += 1
                except Exception as e:  # one bad record must not stop the whole run
                    stats["failed"] += 1
                    log.error("Failed %s: %s", decision_id, e)
                if n % 100 == 0:
                    log.info("... %s/%s (%s MB in database)", n, len(todo), round(database_size_mb(conn)))

            if not dry_run:
                linked = link_citations(conn)
                log.info("Linked %s citations to decisions in the table", linked)
            stats["db_size_mb"] = round(database_size_mb(conn), 1)
            if stats["db_size_mb"] > 0.8 * SUPABASE_FREE_LIMIT_MB:
                log.warning("Database is %s MB - Supabase Free allows %s MB.", stats["db_size_mb"], SUPABASE_FREE_LIMIT_MB)
        except Exception as e:
            error = str(e)
            raise
        finally:
            if run_id:
                conn.execute(
                    "UPDATE sync_runs SET finished_at = %s, found = %s, imported = %s, updated = %s, "
                    "skipped = %s, failed = %s, error = %s WHERE id = %s",
                    (datetime.now(timezone.utc), stats["found"], stats["imported"], stats["updated"],
                     stats["skipped"], stats["failed"], error, run_id),
                )

    log.info("Done: %s", stats)
    return stats


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Import BGer decisions from OpenCaseLaw.")
    p.add_argument("--initial", action="store_true", help=f"initial load: all decisions decided {MIN_DECISION_DATE} to {MAX_DECISION_DATE or 'today'}")
    p.add_argument("--days", type=int, default=3, help="daily mode: look back N days of publications (default 3)")
    p.add_argument("--since", type=date.fromisoformat, help="daily mode: publications since YYYY-MM-DD")
    p.add_argument("--limit", type=int, help="import at most N decisions (for testing)")
    p.add_argument("--refresh", action="store_true", help="re-download decisions that are already stored")
    p.add_argument("--dry-run", action="store_true", help="list what would be imported, write nothing")
    a = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stats = run_sync(a.initial, a.days, a.since, a.limit, a.refresh, a.dry_run)
    return 1 if stats["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
