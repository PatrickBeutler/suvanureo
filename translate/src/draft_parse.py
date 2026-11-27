"""Parse writer JSON without treating schema examples as real drafts."""

from __future__ import annotations

import re

from .llm import extract_json_object

_PLACEHOLDERS = {
    "notice",
    "beitrag",
    "text",
    "<notice française complète>",
    "<vollständiger deutscher beitrag>",
}


def draft_too_short(text: str, *, min_chars: int = 120) -> bool:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if len(cleaned) < min_chars:
        return True
    if cleaned.lower() in _PLACEHOLDERS:
        return True
    return False


def parse_writer_draft(raw: str) -> dict:
    try:
        data = extract_json_object(raw)
    except Exception:
        text = (raw or "").strip()
        return {
            "text": text,
            "coverage": [],
            "invalid_json": True,
            "empty": draft_too_short(text),
        }
    text = str(
        data.get("text")
        or data.get("beitrag")
        or data.get("notice")
        or data.get("contenu")
        or ""
    ).strip()
    # If the model put the whole notice outside JSON, keep the raw body when the field is a placeholder.
    if draft_too_short(text) and (raw or "").strip() and not draft_too_short(raw):
        stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.I)
        if not stripped.lstrip().startswith("{"):
            text = stripped
    coverage = data.get("coverage") if isinstance(data.get("coverage"), list) else []
    return {
        "text": text,
        "coverage": coverage,
        "invalid_json": False,
        "empty": draft_too_short(text),
    }
