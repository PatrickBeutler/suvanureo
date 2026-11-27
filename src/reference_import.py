"""
Import the human reference summaries (HTML export) as ground truth into
the tables triage and summaries.

Rules
-----
triage (one row per decision, all locked: decision_block = true)
  - decision has a reference entry      -> relevant,     relevance_score 100
  - decision has no reference entry     -> not_relevant, relevance_score 0
    (only decisions decided in the reference range and already in the database)
summaries (locked: summary_block = true)
  - only entries with text in BOTH languages AND an author
  - "Text DE" -> short_description_de, "Text FR" -> short_description_fr, author unchanged
  - created_at / updated_at = time of import

Usage
-----
  python reference_import.py export.html                  # one file with one or many entries
  python reference_import.py exports/                     # a folder of .html files
  python reference_import.py a.html b.html --dry-run      # match + report, write nothing
  python reference_import.py export.html --parse-only     # check the HTML only, no database
Options: --from 2025-08-01 --to 2026-03-31 (reference range, decision dates)

Always writes reference_import_report.csv with one line per entry (what happened and why).
Re-running is safe: triage rows are overwritten, reference summaries are replaced.

Env: DATABASE_URL (same as sync.py)
"""

import argparse
import csv
import logging
import os
import re
import sys
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

log = logging.getLogger("reference-import")

REF_FROM = date(2025, 8, 1)
REF_TO = date(2026, 3, 31)
REPORT_FILE = "reference_import_report.csv"

DOCKET_RE = re.compile(r"\b(\d{1,2}[A-Z]{1,2}[_.]\d{1,5}/\d{4})\b")
MONTHS = {
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "april": 4, "mai": 5, "juni": 6, "juli": 7,
    "august": 8, "september": 9, "oktober": 10, "november": 11, "dezember": 12,
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "juin": 6, "juillet": 7,
    "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12,
}
DATE_RE = re.compile(r"(\d{1,2})\.?\s+([A-Za-zÄÖÜäöüéèûôà]+)\s+(\d{4})")


# ---------- HTML parsing ----------
class _Blocks(HTMLParser):
    """Turn the export into a flat list of blocks: ('hr',), ('h1', text), ('h2', text),
    ('p', text, [hrefs])."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self._tag, self._text, self._hrefs = [], None, [], []

    def handle_starttag(self, tag, attrs):
        if tag == "hr":
            self.blocks.append(("hr",))
        elif tag in ("h1", "h2", "p"):
            self._tag, self._text, self._hrefs = tag, [], []
        elif tag == "a" and self._tag:
            href = dict(attrs).get("href")
            if href:
                self._hrefs.append(href)
        elif tag == "br" and self._tag:
            self._text.append("\n")

    def handle_endtag(self, tag):
        if tag == self._tag:
            text = re.sub(r"[ \t\r\f\v]+", " ", "".join(self._text))
            text = "\n".join(line.strip() for line in text.split("\n")).strip()
            self.blocks.append((tag, text, self._hrefs) if tag == "p" else (tag, text))
            self._tag = None

    def handle_data(self, data):
        if self._tag:
            self._text.append(data)


def _section_key(heading: str) -> str | None:
    h = heading.lower()
    if "text" in h and re.search(r"\bde\b|deutsch", h):
        return "de"
    if "text" in h and re.search(r"\bfr\b|fran", h):
        return "fr"
    if "link" in h:
        return "link"
    if "autor" in h or "author" in h or "auteur" in h:
        return "author"
    return None


def _parse_date(title: str) -> date | None:
    m = DATE_RE.search(title)
    if not m:
        return None
    month = MONTHS.get(m.group(2).lower())
    try:
        return date(int(m.group(3)), month, int(m.group(1))) if month else None
    except ValueError:
        return None


def parse_export(html: str, source: str = "") -> list[dict]:
    """Return one dict per <h1> entry: title, dockets, decision_date, text_de, text_fr, link, author."""
    p = _Blocks()
    p.feed(html)
    entries, cur, section = [], None, None
    for b in p.blocks:
        if b[0] == "h1":
            cur = {"source": source, "title": b[1], "dockets": DOCKET_RE.findall(b[1]),
                   "decision_date": _parse_date(b[1]), "de": [], "fr": [], "link": [], "author": []}
            entries.append(cur)
            section = None
        elif cur is None:
            continue
        elif b[0] == "h2":
            section = _section_key(b[1])
        elif b[0] == "p" and section:
            if section == "link":
                cur["link"] += b[2] or ([b[1]] if b[1] else [])
                cur["dockets"] += [d for d in DOCKET_RE.findall(" ".join(b[2]) + " " + b[1])
                                   if d not in cur["dockets"]]
            elif b[1]:
                cur[section].append(b[1])
    for e in entries:
        e["text_de"] = "\n\n".join(e.pop("de")) or None
        e["text_fr"] = "\n\n".join(e.pop("fr")) or None
        e["author"] = ", ".join(e["author"]) or None
        e["link"] = e["link"][0] if e["link"] else None
        e["complete"] = bool(e["text_de"] and e["text_fr"] and e["author"])
    return entries


def load_entries(paths: list[str]) -> list[dict]:
    files = []
    for p in map(Path, paths):
        if p.is_dir():
            found = sorted(p.glob("*.htm*"))
            if not found:
                log.warning("No .html files in folder %s", p)
            files += found
        elif p.is_file():
            files.append(p)
        else:
            sys.exit(f"Path not found: '{p}'. Put paths with spaces or brackets in double quotes, "
                     f'e.g. python reference_import.py "C:\\my folder\\01_BGER decisions" --parse-only')
    log.info("Reading %s HTML file(s)", len(files))
    entries = []
    for f in files:
        found = parse_export(f.read_text(encoding="utf-8", errors="replace"), source=f.name)
        if not found:
            log.warning("No entries found in %s", f)
        entries += found
    return entries


# ---------- database ----------
def match_decision(conn, entry: dict) -> str | None:
    """Find decisions.decision_id for an entry: docket number (also joined dockets), date as tie-breaker."""
    for docket in entry["dockets"]:
        rows = conn.execute(
            "SELECT decision_id, decision_date FROM decisions "
            "WHERE docket_number = %s OR raw -> 'joined_dockets' ? %s",
            (docket, docket),
        ).fetchall()
        if len(rows) == 1:
            return rows[0][0]
        if rows:
            same_day = [r for r in rows if r[1] == entry["decision_date"]]
            return (same_day or rows)[0][0]
    return None


def upsert_triage(conn, decision_id: str, relevant: bool):
    conn.execute(
        "INSERT INTO triage (decision_id, relevance_score, relevance_decision, decision_block, updated_at) "
        "VALUES (%s, %s, %s, true, now()) "
        "ON CONFLICT (decision_id) DO UPDATE SET relevance_score = EXCLUDED.relevance_score, "
        "relevance_decision = EXCLUDED.relevance_decision, decision_block = true, updated_at = now()",
        (decision_id, 100 if relevant else 0, "relevant" if relevant else "not_relevant"),
    )


def replace_reference_summary(conn, decision_id: str, e: dict):
    """Replace this author's locked reference summary for the decision (keeps re-runs idempotent)."""
    conn.execute(
        "DELETE FROM summaries WHERE decision_id = %s AND author = %s AND summary_block = true",
        (decision_id, e["author"]),
    )
    conn.execute(
        "INSERT INTO summaries (decision_id, short_description_fr, short_description_de, author, "
        "summary_block, created_at, updated_at) VALUES (%s, %s, %s, %s, true, now(), now())",
        (decision_id, e["text_fr"], e["text_de"], e["author"]),
    )


def run(paths, ref_from=REF_FROM, ref_to=REF_TO, dry_run=False, parse_only=False, database_url=None) -> dict:
    entries = load_entries(paths)
    stats = {"entries": len(entries), "complete": sum(e["complete"] for e in entries),
             "no_docket": sum(not e["dockets"] for e in entries), "matched": 0, "unmatched": 0,
             "relevant": 0, "not_relevant": 0, "summaries": 0, "outside_range": 0}
    log.info("Parsed %s entries (%s with DE + FR + author)", stats["entries"], stats["complete"])

    report = []
    if parse_only:
        for e in entries:
            report.append({**_report_base(e), "result": "parsed" if e["dockets"] else "no docket number found"})
        _write_report(report)
        log.info("Done (parse only): %s", stats)
        return stats

    import psycopg

    with psycopg.connect(database_url or os.environ["DATABASE_URL"], autocommit=True) as conn:
        n, first, last = conn.execute(
            "SELECT count(*), min(decision_date), max(decision_date) FROM decisions "
            "WHERE decision_date BETWEEN %s AND %s", (ref_from, ref_to)).fetchone()
        log.info("Database: %s decisions decided %s to %s (range %s to %s)", n, first, last, ref_from, ref_to)
        if not n or (first and (first - ref_from).days > 7) or (last and (ref_to - last).days > 7):
            log.warning("The database does not seem to cover the whole range yet. Finish "
                        "'python sync.py --initial' first, otherwise decisions are missing from the triage.")

        relevant_ids = {}
        for e in entries:
            decision_id = match_decision(conn, e) if e["dockets"] else None
            if not decision_id:
                stats["unmatched"] += 1
                report.append({**_report_base(e), "result": "not found in database" if e["dockets"]
                               else "no docket number found"})
                continue
            stats["matched"] += 1
            d = e["decision_date"]
            if d and not (ref_from <= d <= ref_to):
                stats["outside_range"] += 1
            relevant_ids.setdefault(decision_id, []).append(e)
            report.append({**_report_base(e), "decision_id": decision_id,
                           "result": "relevant + summary" if e["complete"] else
                           "relevant, no summary (" + _missing(e) + ")"})

        if dry_run:
            stats["relevant"] = len(relevant_ids)
            stats["summaries"] = sum(any(x["complete"] for x in v) for v in relevant_ids.values())
            stats["not_relevant"] = conn.execute(
                "SELECT count(*) FROM decisions WHERE decision_date BETWEEN %s AND %s "
                "AND NOT (decision_id = ANY(%s))", (ref_from, ref_to, list(relevant_ids))).fetchone()[0]
        else:
            for decision_id, es in relevant_ids.items():
                with conn.transaction():
                    upsert_triage(conn, decision_id, relevant=True)
                    for e in es:
                        if e["complete"]:
                            replace_reference_summary(conn, decision_id, e)
                            stats["summaries"] += 1
                stats["relevant"] += 1
            # Every other decision in the range that is already in the database: not relevant, locked
            stats["not_relevant"] = conn.execute(
                "INSERT INTO triage (decision_id, relevance_score, relevance_decision, decision_block, updated_at) "
                "SELECT decision_id, 0, 'not_relevant', true, now() FROM decisions "
                "WHERE decision_date BETWEEN %s AND %s AND NOT (decision_id = ANY(%s)) "
                "ON CONFLICT (decision_id) DO UPDATE SET relevance_score = 0, "
                "relevance_decision = 'not_relevant', decision_block = true, updated_at = now()",
                (ref_from, ref_to, list(relevant_ids)),
            ).rowcount

    _write_report(report)
    log.info("Done%s: %s", " (dry run, nothing written)" if dry_run else "", stats)
    log.info("Details per entry: %s", REPORT_FILE)
    return stats


def _missing(e):
    return ", ".join(k for k, v in (("DE", e["text_de"]), ("FR", e["text_fr"]), ("author", e["author"])) if not v)


def _report_base(e):
    return {"source": e["source"], "title": e["title"], "dockets": " ".join(e["dockets"]),
            "decision_date": e["decision_date"], "has_de": bool(e["text_de"]),
            "has_fr": bool(e["text_fr"]), "author": e["author"] or "", "decision_id": ""}


def _write_report(rows):
    fields = ["source", "title", "dockets", "decision_date", "has_de", "has_fr", "author", "decision_id", "result"]
    with open(REPORT_FILE, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig: opens cleanly in Excel
        w = csv.DictWriter(f, fieldnames=fields, delimiter=";")
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Import reference summaries into triage and summaries.")
    ap.add_argument("paths", nargs="+", help="HTML export file(s) or folder(s)")
    ap.add_argument("--from", dest="ref_from", type=date.fromisoformat, default=REF_FROM)
    ap.add_argument("--to", dest="ref_to", type=date.fromisoformat, default=REF_TO)
    ap.add_argument("--dry-run", action="store_true", help="match and report, write nothing")
    ap.add_argument("--parse-only", action="store_true", help="only parse the HTML, no database")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(a.paths, a.ref_from, a.ref_to, a.dry_run, a.parse_only)
    return 0


if __name__ == "__main__":
    sys.exit(main())
