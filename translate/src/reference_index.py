"""Offline reference database from the 45 training pairs only.

Annotations are lexical alignments, marked automatic_unreviewed.
No editorial motive is invented. Holdout / validation ids are excluded.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .config_loader import judgements_dir
from .extractor import detect_language, extract_provisions, segment_judgment, source_hash
from .html_parse import _section_paras

ROOT = Path(__file__).resolve().parents[1]
INDEX_PATH = ROOT / "data" / "reference_index.jsonl"
TRAIN_PATH = ROOT / "data" / "train_cases.json"
VAL_PATH = ROOT / "data" / "validation_cases.json"


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-zäöüàâçéèêëïîôùû0-9]{4,}", (text or "").lower()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def validation_ids() -> set[str]:
    if not VAL_PATH.is_file():
        return set()
    rows = json.loads(VAL_PATH.read_text(encoding="utf-8"))
    return {r["id"] if isinstance(r, dict) else r for r in rows}


def train_rows() -> list[dict]:
    rows = json.loads((ROOT / "data" / "train45_form_guess.json").read_text(encoding="utf-8"))
    blocked = validation_ids()
    return [r for r in rows if r.get("id") not in blocked]


def _relation(gold: str, segment: str) -> str:
    if not gold or not segment:
        return "unaligned"
    g = re.sub(r"\s+", " ", gold.lower()).strip()
    s = re.sub(r"\s+", " ", segment.lower())
    if len(g) > 40 and g[:80] in s:
        return "verbatim"
    score = _jaccard(_tokens(gold), _tokens(segment))
    if score >= 0.45:
        return "paraphrase"
    if score >= 0.18:
        return "abstracted"
    return "weak"


def _docket(text: str, export_id: str) -> str:
    m = re.search(r"\b(\d[A-Z]_\d+/\d{4})\b", text)
    if m:
        return m.group(1)
    tail = export_id.replace("Export_", "")
    m2 = re.match(r"(\d[A-Z])_(\d+)_(\d{4})", tail)
    if m2:
        return f"{m2.group(1)}_{m2.group(2)}/{m2.group(3)}"
    return ""


def _domain(export_id: str) -> list[str]:
    if "8C_" in export_id or "9C_" in export_id:
        return ["social_insurance"]
    if "4A_" in export_id:
        return ["civil"]
    return ["unspecified"]


def build_record(row: dict) -> dict:
    export_id = row["id"]
    original_path = judgements_dir() / f"{export_id}_ORIGINAL.txt"
    html_path = judgements_dir() / f"{export_id}.html"
    original = original_path.read_text(encoding="utf-8")
    html = html_path.read_text(encoding="utf-8") if html_path.is_file() else ""
    de_paras = _section_paras(html, "Text DE")
    fr_paras = _section_paras(html, "Text FR")
    de = "\n\n".join(de_paras)
    fr = "\n\n".join(fr_paras)
    segments = segment_judgment(original)
    gold_tokens = _tokens(de + "\n" + fr)
    selected = []
    omitted = []
    for para in de_paras:
        best = None
        best_score = 0.0
        pt = _tokens(para)
        for seg in segments:
            if seg.kind == "rubrum":
                continue
            score = _jaccard(pt, _tokens(seg.text))
            if score > best_score:
                best_score = score
                best = seg
        selected.append(
            {
                "reference_paragraph": para[:500],
                "segment_id": best.segment_id if best else "",
                "relation": _relation(para, best.text if best else ""),
                "overlap": round(best_score, 3),
                "annotation_status": "automatic_unreviewed",
            }
        )
    for seg in segments:
        if seg.kind not in {"facts", "considerations"}:
            continue
        if _jaccard(_tokens(seg.text), gold_tokens) < 0.08 and len(seg.text) > 80:
            omitted.append(
                {
                    "segment_id": seg.segment_id,
                    "label": re.sub(r"\s+", " ", seg.text)[:140],
                    "note": "no_lexical_overlap_with_reference",
                    "annotation_status": "automatic_unreviewed",
                }
            )
    provisions = extract_provisions(original + "\n" + de)
    questions = [de_paras[0][:240]] if de_paras else []
    profile_bits = provisions + questions + [s.get("reference_paragraph", "")[:180] for s in selected]
    return {
        "case_id": _docket(original, export_id) or export_id,
        "export_id": export_id,
        "source_language": detect_language(original),
        "source_sha256": source_hash(original),
        "docket": _docket(original, export_id),
        "author": str(row.get("author") or ""),
        "legal_domains": _domain(export_id),
        "legal_questions": questions,
        "legal_provisions": provisions[:40],
        "selected_units": selected,
        "omitted_topics": omitted[:30],
        "reference_de": de,
        "reference_fr": fr,
        "original_path": f"judgements/{export_id}_ORIGINAL.txt",
        "original_text": original,
        "editorial_profile": "\n".join(profile_bits)[:6000],
        "annotation_status": "automatic_unreviewed",
        "split": "train",
        "original_chars": len(original),
    }


def load_index() -> list[dict]:
    if not INDEX_PATH.is_file():
        return []
    rows = []
    for line in INDEX_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def write_index(records: list[dict]) -> None:
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
    INDEX_PATH.write_text(payload, encoding="utf-8")


def ensure_split_files() -> None:
    train = json.loads((ROOT / "data" / "train45_form_guess.json").read_text(encoding="utf-8"))
    hold = json.loads((ROOT / "data" / "holdout10_form_guess.json").read_text(encoding="utf-8"))
    TRAIN_PATH.write_text(
        json.dumps([{"id": r["id"], "split": "train"} for r in train], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    VAL_PATH.write_text(
        json.dumps([{"id": r["id"], "split": "validation"} for r in hold], ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_reference_index(*, rebuild: bool = False) -> list[dict]:
    ensure_split_files()
    existing = {} if rebuild else {r["source_sha256"]: r for r in load_index()}
    # Also index by export id so a changed hash recomputes that case only.
    by_id = {} if rebuild else {r["export_id"]: r for r in load_index()}
    blocked = validation_ids()
    records = []
    for row in train_rows():
        if row["id"] in blocked:
            continue
        original = (judgements_dir() / f"{row['id']}_ORIGINAL.txt").read_text(encoding="utf-8")
        digest = hashlib.sha256(original.encode("utf-8")).hexdigest()
        cached = by_id.get(row["id"])
        if cached and cached.get("source_sha256") == digest and cached["export_id"] not in blocked:
            records.append(cached)
            continue
        if digest in existing and existing[digest].get("export_id") not in blocked:
            records.append(existing[digest])
            continue
        records.append(build_record(row))
    leaked = [r["export_id"] for r in records if r["export_id"] in blocked]
    if leaked:
        raise RuntimeError(f"Validierungsfälle im Referenzindex: {leaked}")
    write_index(records)
    return records
