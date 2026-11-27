"""Lossless segmentation and deterministic juridical units.

Quotes are checked against the original. Nothing is dropped: every character
belongs to exactly one segment.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .schemas import Segment, SourceRef, Unit

_PROVISION = re.compile(
    r"\ba?Art\.?\s*\d+[a-z]?(?:\s*(?:Abs\.?|al\.?|lit\.?)\s*\d+[a-z]?)?"
    r"(?:\s*(?:Abs\.?|al\.?|lit\.?)\s*\d+[a-z]?)?",
    re.I,
)
_AMOUNT = re.compile(
    r"\b(?:CHF|Fr\.)\s*[0-9][0-9'’.\s]{0,14}|\b[0-9]{1,3}(?:['’][0-9]{3})+\b|\b\d+(?:[.,]\d+)?\s*%"
)

_MAJOR = [
    ("facts", re.compile(r"(?m)^Sachverhalt\s*:|^Faits\s*:", re.I)),
    ("considerations", re.compile(r"(?m)^Erwägungen\s*:|^Considérant en droit\s*:", re.I)),
    ("dispositive", re.compile(r"(?m)^Demnach erkennt das Bundesgericht|^Par ces motifs\b", re.I)),
]
_ERW = re.compile(
    r"(?m)^[ \t]*(?:(\d+\.\d+(?:\.\d+)*)\.?|(\d+)\.)(?:[ \t]+|$)"
)
_LETTER = re.compile(r"(?m)^[ \t]*([A-Z](?:\.[a-z])?)\.\s*")


def source_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def detect_language(text: str) -> str:
    head = text[:2500]
    fr = len(re.findall(r"(?i)\b(considérant|arrêt|recours|faits)\b", head))
    de = len(re.findall(r"(?i)\b(erwägungen|urteil|beschwerde|sachverhalt)\b", head))
    return "fr" if fr > de else "de"


def segment_judgment(text: str) -> list[Segment]:
    """Partition text[0:len] exactly."""
    if text is None:
        text = ""
    found: list[tuple[int, str]] = []
    for kind, pat in _MAJOR:
        m = pat.search(text)
        if m:
            found.append((m.start(), kind))
    found.sort()
    # Drop a later marker that starts at the same offset.
    uniq: list[tuple[int, str]] = []
    for pos, kind in found:
        if uniq and uniq[-1][0] == pos:
            continue
        uniq.append((pos, kind))

    ranges: list[tuple[int, int, str]] = []
    if not uniq:
        ranges.append((0, len(text), "unclassified"))
    else:
        if uniq[0][0] > 0:
            ranges.append((0, uniq[0][0], "rubrum"))
        for i, (pos, kind) in enumerate(uniq):
            end = uniq[i + 1][0] if i + 1 < len(uniq) else len(text)
            if end < pos:
                continue
            ranges.append((pos, end, kind))
        covered = ranges[-1][1] if ranges else 0
        if covered < len(text):
            ranges.append((covered, len(text), "unclassified"))

    segments: list[Segment] = []
    for start, end, kind in ranges:
        if kind in {"facts", "considerations"}:
            segments.extend(_subsplit(text, start, end, kind))
        else:
            sid = {"rubrum": "R0", "dispositive": "D0", "unclassified": "U0"}.get(kind, "X0")
            # Keep unique if multiple unclassified
            if any(s.segment_id == sid for s in segments):
                sid = f"{sid}_{start}"
            segments.append(
                Segment(
                    segment_id=sid,
                    kind=kind,  # type: ignore[arg-type]
                    number="",
                    text=text[start:end],
                    start=start,
                    end=end,
                )
            )
    _assert_lossless(text, segments)
    return segments


def _subsplit(text: str, start: int, end: int, kind: str) -> list[Segment]:
    chunk = text[start:end]
    pat = _ERW if kind == "considerations" else _LETTER
    marks = list(pat.finditer(chunk))
    pieces: list[tuple[int, int, str]] = []
    if not marks:
        prefix = "E" if kind == "considerations" else "S"
        return [
            Segment(
                segment_id=f"{prefix}0",
                kind=kind,  # type: ignore[arg-type]
                number="",
                text=chunk,
                start=start,
                end=end,
            )
        ]
    if marks[0].start() > 0:
        pieces.append((0, marks[0].start(), ""))
    for i, m in enumerate(marks):
        nxt = marks[i + 1].start() if i + 1 < len(marks) else len(chunk)
        pieces.append((m.start(), nxt, m.group(1) or m.group(2) or ""))
    out: list[Segment] = []
    prefix = "E" if kind == "considerations" else "S"
    for i, (a, b, num) in enumerate(pieces):
        label = num.replace(".", "_") if num else f"pre{i}"
        sid = f"{prefix}_{label}"
        if any(s.segment_id == sid for s in out):
            sid = f"{sid}_{i}"
        out.append(
            Segment(
                segment_id=sid,
                kind=kind,  # type: ignore[arg-type]
                number=num,
                text=chunk[a:b],
                start=start + a,
                end=start + b,
            )
        )
    return out


def _assert_lossless(text: str, segments: list[Segment]) -> None:
    if not segments:
        if text:
            raise RuntimeError("Segmentierung hat Text verworfen.")
        return
    cursor = 0
    for seg in segments:
        if seg.start != cursor or seg.end < seg.start:
            raise RuntimeError(
                f"Segmentlücke oder Überlappung bei {seg.segment_id}: {cursor} -> {seg.start}"
            )
        if text[seg.start : seg.end] != seg.text:
            raise RuntimeError(f"Segmenttext weicht vom Original ab: {seg.segment_id}")
        cursor = seg.end
    if cursor != len(text):
        raise RuntimeError(f"Segmentierung endet bei {cursor}, Original hat {len(text)}.")


def extract_provisions(text: str) -> list[str]:
    seen: list[str] = []
    for m in _PROVISION.finditer(text or ""):
        norm = re.sub(r"\s+", " ", m.group(0)).strip()
        if norm not in seen:
            seen.append(norm)
    return seen


def provision_key(value: str) -> str:
    """Compare DE/FR citation spellings as the same norm."""
    text = re.sub(r"\s+", " ", (value or "").lower()).strip()
    text = re.sub(r"\ba?art\.?", "art", text)
    text = re.sub(r"\babs\.?", "abs", text)
    text = re.sub(r"\bal\.?", "abs", text)
    text = re.sub(r"\blit\.?", "lit", text)
    text = re.sub(r"[^a-z0-9]+", "", text)
    return text


def extract_amounts(text: str) -> list[str]:
    seen: list[str] = []
    for m in _AMOUNT.finditer(text or ""):
        raw = re.sub(r"\s+", " ", m.group(0)).strip()
        if raw and raw not in seen:
            seen.append(raw)
    return seen


def _speaker_for(kind: str, body: str) -> tuple[str, str]:
    low = body[:400].lower()
    if kind == "facts":
        return "narrative", "narrative"
    if "beschwerdeführer" in low or "recourant" in low:
        if "bundesgericht" in low or "tribunal fédéral" in low:
            return "federal_court", "confirmed"
        return "party", "narrative"
    if "vorinstanz" in low or "instance précédente" in low or "tribunal cantonal" in low:
        return "lower_court", "narrative"
    if "bundesgericht" in low or "tribunal fédéral" in low:
        return "federal_court", "confirmed"
    return "unknown", "unspecified"


def units_from_segments(text: str, segments: list[Segment]) -> list[Unit]:
    """One reviewable unit per substantive segment. No editorial preselection."""
    units: list[Unit] = []
    n = 0
    for seg in segments:
        if seg.kind == "rubrum":
            continue
        body = seg.text.strip()
        if len(body) < 40:
            continue
        n += 1
        quote = body if len(body) <= 700 else body[:700]
        if quote not in text:
            raise RuntimeError(f"Zitat nicht im Original: {seg.segment_id}")
        start = text.find(quote)
        speaker, treatment = _speaker_for(seg.kind, body)
        kind = {
            "facts": "fact",
            "considerations": "legal_rule",
            "dispositive": "outcome",
            "unclassified": "other",
        }.get(seg.kind, "other")
        units.append(
            Unit(
                unit_id=f"U{n:03d}",
                kind=kind,
                source_refs=[
                    SourceRef(
                        segment_id=seg.segment_id,
                        quote=quote,
                        start=start,
                        end=start + len(quote),
                    )
                ],
                speaker=speaker,
                court_treatment=treatment,
                legal_provisions=extract_provisions(body)[:12],
                facts=extract_amounts(body)[:8],
                text=body,
            )
        )
    return units


def verify_unit_quotes(text: str, units: list[Unit]) -> list[str]:
    errors = []
    for unit in units:
        for ref in unit.source_refs:
            if text[ref.start : ref.end] != ref.quote and ref.quote not in text:
                errors.append(unit.unit_id)
    return errors


def extract_case(text: str) -> dict:
    segments = segment_judgment(text)
    units = units_from_segments(text, segments)
    return {
        "source_hash": source_hash(text),
        "source_language": detect_language(text),
        "source_chars": len(text),
        "segments": [s.model_dump() for s in segments],
        "units": [u.model_dump() for u in units],
        "legal_provisions": extract_provisions(text),
        "quote_errors": verify_unit_quotes(text, units),
    }


def load_prompt(name: str) -> str:
    path = Path(__file__).resolve().parents[1] / "prompts" / name
    return path.read_text(encoding="utf-8")
