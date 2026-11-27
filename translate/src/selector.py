"""Choose practice-relevant units. Does not write DE or FR."""

from __future__ import annotations

import json
from typing import Any, Callable

from .extractor import load_prompt
from .llm import extract_json_object
from .schemas import RetrievalHit, Unit

Chat = Callable[..., str]


def _unit_brief(unit: Unit) -> dict[str, Any]:
    ref = unit.source_refs[0]
    return {
        "unit_id": unit.unit_id,
        "kind": unit.kind,
        "speaker": unit.speaker,
        "court_treatment": unit.court_treatment,
        "segment_id": ref.segment_id,
        "provisions": unit.legal_provisions[:6],
        "quote": ref.quote[:500],
    }


def _ref_brief(hit: RetrievalHit) -> dict[str, Any]:
    return {
        "export_id": hit.export_id,
        "score": hit.score,
        "reasons": hit.reasons,
        "kept": [
            {"relation": u.get("relation"), "overlap": u.get("overlap"), "snippet": (u.get("reference_paragraph") or "")[:180]}
            for u in hit.selected_units[:4]
        ],
        "omitted": [o.get("segment_id") for o in hit.omitted_topics[:5]],
    }


def select_units(
    *,
    units: list[Unit],
    hits: list[RetrievalHit],
    original_text: str,
    praxisfrage: str = "",
    rules: list[str] | None = None,
    chat: Chat | None = None,
    temperature: float = 0.05,
    max_tokens: int = 2200,
) -> dict[str, Any]:
    if chat is None:
        return _fallback(units, hits, reason="selector_without_model")
    system = load_prompt("selector.txt")
    user = {
        "praxisfrage": praxisfrage,
        "rules": rules or [],
        "units": [_unit_brief(u) for u in units],
        "references": [_ref_brief(h) for h in hits],
        "original_chars": len(original_text),
    }
    # The original stays available. Prompts carry quotes, not a silent cut of the judgment.
    raw = chat(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    try:
        data = extract_json_object(raw)
    except Exception:
        return _fallback(units, hits, reason="selector_json_invalid")
    known = {u.unit_id for u in units}
    selected = []
    for item in data.get("selected") or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("unit_id") or "")
        if uid in known:
            selected.append(
                {
                    "unit_id": uid,
                    "required": bool(item.get("required", True)),
                    "reason": str(item.get("reason") or ""),
                }
            )
    if not selected:
        return _fallback(units, hits, reason="selector_empty")
    omitted = []
    for item in data.get("omitted") or []:
        if isinstance(item, dict) and str(item.get("unit_id") or "") in known:
            omitted.append({"unit_id": item["unit_id"], "reason": str(item.get("reason") or "")})
    return {
        "selected": selected,
        "omitted": omitted,
        "uncertainties": [str(x) for x in (data.get("uncertainties") or [])],
        "alternative_foci": [str(x) for x in (data.get("alternative_foci") or [])],
        "ui_theme": str(data.get("ui_theme") or ""),
        "mode": "llm",
    }


def _fallback(units: list[Unit], hits: list[RetrievalHit], reason: str) -> dict[str, Any]:
    """Prefer consideration units that share provisions with retrieved references."""
    ref_norms: set[str] = set()
    for hit in hits:
        ref_norms.update(hit.legal_provisions)
    scored: list[tuple[int, Unit]] = []
    for unit in units:
        if unit.kind == "outcome":
            continue
        score = 0
        if unit.kind == "legal_rule":
            score += 2
        score += 3 * len(set(unit.legal_provisions) & ref_norms)
        if unit.speaker == "federal_court":
            score += 1
        scored.append((score, unit))
    scored.sort(key=lambda x: (-x[0], x[1].unit_id))
    chosen = [u for s, u in scored if s >= 2][:6] or [u for _, u in scored[:3]]
    return {
        "selected": [
            {"unit_id": u.unit_id, "required": True, "reason": "deterministischer Fallback"}
            for u in chosen
        ],
        "omitted": [],
        "uncertainties": [reason],
        "alternative_foci": [],
        "ui_theme": "",
        "mode": "fallback",
    }
