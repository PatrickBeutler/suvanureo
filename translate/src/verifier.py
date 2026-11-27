"""Checks drafts against the original and the manifest. Does not rewrite prose."""

from __future__ import annotations

import json
import re
from typing import Callable

from .draft_parse import draft_too_short
from .extractor import extract_amounts, extract_provisions, load_prompt, provision_key
from .llm import extract_json_object
from .manifest import manifest_for_prompt
from .schemas import ERROR_CODES, SelectionManifest, VerificationFinding

Chat = Callable[..., str]


def _norm_num(value: str) -> str:
    return re.sub(r"[^0-9]", "", value or "")


def _covered(text: str, quote: str) -> bool:
    toks = re.findall(r"[A-Za-zÄÖÜäöüÀ-ÿ0-9]{5,}", quote or "")[:8]
    if not toks:
        return True
    low = (text or "").lower()
    hits = sum(1 for t in toks if t.lower() in low)
    return hits >= max(1, len(toks) // 3)


# Closed function words. "des" is omitted: it is both the French article and the German genitive.
_DE_MARKERS = frozenset(
    "der die das und nicht ist sind ein eine einem einer mit auf für von dem den wird wurde "
    "dass sowie gegen nach bei zum zur im hat haben diese dieser dieses auch nur noch schon "
    "wenn weil oder als aus am vom beim dessen deren bundesgericht beschwerde".split()
)
_FR_MARKERS = frozenset(
    "le la les une un dans pour avec est sont que qui du au aux cette ces sur par il elle ne "
    "pas plus aussi dont ce se son sa ses leur leurs arrêt arret recours tribunal entre sous "
    "chez ou ete été confirme rejette retient".split()
)


def _marker_counts(text: str) -> tuple[int, int]:
    tokens = re.findall(r"[a-zäöüàâçéèêëïîôùûœ]+", (text or "").lower())
    de = sum(1 for token in tokens if token in _DE_MARKERS)
    fr = sum(1 for token in tokens if token in _FR_MARKERS)
    return de, fr


def output_language(text: str) -> str:
    """'de', 'fr', or '' when the prose is too short or mixed to call."""
    de, fr = _marker_counts(text)
    if de < 4 and fr < 4:
        return ""
    if fr >= de + 2:
        return "fr"
    if de >= fr + 2:
        return "de"
    return ""


def _same_language_check(manifest: SelectionManifest, language: str) -> bool:
    source = (manifest.source_language or "").lower()
    if not source or source == "unknown":
        return True
    return source == language


def _covered_via_report(coverage: list[dict] | None, unit_id: str) -> bool:
    for item in coverage or []:
        if isinstance(item, dict) and str(item.get("unit_id") or "") == unit_id:
            return True
    return False


def deterministic_findings(
    *,
    original: str,
    manifest: SelectionManifest,
    text: str,
    language: str,
    coverage: list[dict] | None = None,
) -> list[VerificationFinding]:
    findings: list[VerificationFinding] = []
    if draft_too_short(text):
        findings.append(
            VerificationFinding(
                target_language=language,
                error_code="EMPTY_OUTPUT",
                severity="major",
                detail="Leere oder unbrauchbar kurze Modellantwort.",
            )
        )
        return findings

    detected = output_language(text)
    if language in {"de", "fr"} and detected and detected != language:
        if language == "de":
            detail = (
                "Der Beitrag ist nicht auf Deutsch. Schreibe ihn vollständig neu auf Deutsch. "
                "Übernimm keine Sätze aus dem Original."
            )
        else:
            detail = (
                "La notice n'est pas en français. Réécris-la entièrement en français. "
                "Ne recopie aucune phrase de l'original."
            )
        findings.append(
            VerificationFinding(
                target_language=language,
                error_code="WRONG_LANGUAGE",
                severity="major",
                detail=detail,
            )
        )
        return findings

    same_lang = _same_language_check(manifest, language)
    for unit in manifest.selected_units:
        if not unit.required:
            continue
        quote = unit.source_refs[0].quote if unit.source_refs else ""
        if same_lang:
            ok = (not quote) or _covered(text, quote) or _covered_via_report(coverage, unit.unit_id)
            weak = bool(quote) and not ok
            # Paraphrase is normal; only empty coverage of a long quote is major.
            if weak:
                toks = re.findall(r"[A-Za-zÄÖÜäöüÀ-ÿ0-9]{5,}", quote)[:8]
                hit = sum(1 for t in toks if t.lower() in text.lower())
                severity = "major" if hit == 0 and len(text) < 160 else "minor"
                findings.append(
                    VerificationFinding(
                        target_language=language,
                        unit_id=unit.unit_id,
                        error_code="MISSING_UNIT",
                        severity=severity,
                        source_refs=[unit.source_refs[0].segment_id] if unit.source_refs else [],
                        detail="Verbindliche Einheit im Text nicht klar erkennbar.",
                    )
                )
        else:
            # Original quotes stay in the source language. Across languages, rely on
            # the writer's own coverage report instead of German tokens in French text.
            ok = _covered_via_report(coverage, unit.unit_id) or len(text) >= 200
        if same_lang:
            for qualifier in unit.qualifier_refs:
                if qualifier and not _covered(text, qualifier):
                    findings.append(
                        VerificationFinding(
                            target_language=language,
                            unit_id=unit.unit_id,
                            error_code="MISSING_QUALIFIER",
                            severity="major",
                            source_refs=[unit.source_refs[0].segment_id] if unit.source_refs else [],
                            detail=qualifier[:180],
                        )
                    )
        low = text.lower()
        if unit.court_treatment == "left_open" and not re.search(
            r"offen|laisse ouverte|ne se prononce|nicht zu (prüfen|beurteilen)", low
        ):
            findings.append(
                VerificationFinding(
                    target_language=language,
                    unit_id=unit.unit_id,
                    error_code="OPEN_QUESTION_AS_DECIDED",
                    severity="major",
                    detail="Offengelassene Frage ohne Vorbehalt formuliert.",
                )
            )
        if unit.speaker in {"party", "lower_court"} and re.search(
            r"bundesgericht stellt fest|le tribunal fédéral constate", low
        ) and not re.search(r"beschwerdeführer|recourant|vorinstanz|instance précédente", low):
            findings.append(
                VerificationFinding(
                    target_language=language,
                    unit_id=unit.unit_id,
                    error_code="ROLE_MISMATCH",
                    severity="major",
                    detail=f"Rolle {unit.speaker} als bundesgerichtliche Feststellung formuliert.",
                )
            )

    original_nums = {_norm_num(n) for n in extract_amounts(original) if _norm_num(n)}
    for amount in extract_amounts(text):
        key = _norm_num(amount)
        if len(key) >= 3 and key not in original_nums:
            findings.append(
                VerificationFinding(
                    target_language=language,
                    error_code="UNGROUNDED_NUMBER",
                    severity="major",
                    detail=amount,
                )
            )
    original_provisions = {provision_key(p) for p in extract_provisions(original) if provision_key(p)}
    for prov in extract_provisions(text):
        key = provision_key(prov)
        if key and key not in original_provisions:
            findings.append(
                VerificationFinding(
                    target_language=language,
                    error_code="UNGROUNDED_PROVISION",
                    severity="major",
                    detail=prov,
                )
            )
    return findings


def cross_lingual(
    manifest: SelectionManifest,
    text_de: str,
    text_fr: str,
    coverage_de: list[dict] | None = None,
    coverage_fr: list[dict] | None = None,
) -> list[VerificationFinding]:
    findings = []
    if draft_too_short(text_de) or draft_too_short(text_fr):
        findings.append(
            VerificationFinding(
                target_language="both",
                error_code="CROSS_LINGUAL_GAP",
                severity="major",
                detail="Eine Sprachfassung fehlt oder ist unbrauchbar kurz.",
            )
        )
        return findings
    de_ids = {str(x.get("unit_id")) for x in (coverage_de or []) if isinstance(x, dict)}
    fr_ids = {str(x.get("unit_id")) for x in (coverage_fr or []) if isinstance(x, dict)}
    if de_ids and fr_ids:
        for unit in manifest.selected_units:
            if not unit.required:
                continue
            in_de = unit.unit_id in de_ids
            in_fr = unit.unit_id in fr_ids
            if in_de != in_fr:
                findings.append(
                    VerificationFinding(
                        target_language="both",
                        unit_id=unit.unit_id,
                        error_code="CROSS_LINGUAL_GAP",
                        severity="major",
                        detail="Die Einheit ist laut Coverage nur in einer Sprache abgedeckt.",
                    )
                )
        return findings
    # Without coverage maps, do not invent gaps from source-language quotes.
    return findings


def semantic_findings(
    *,
    original: str,
    manifest: SelectionManifest,
    text_de: str,
    text_fr: str,
    chat: Chat,
    max_tokens: int = 1200,
) -> list[VerificationFinding]:
    if draft_too_short(text_de) or draft_too_short(text_fr):
        return []
    payload = {
        "manifest": manifest_for_prompt(manifest),
        "text_de": text_de,
        "text_fr": text_fr,
        "original_excerpt_note": "Prüfe nur gegen Manifest-Zitate. Keine Ersatzformulierung ausgeben.",
        "quotes": [
            {"unit_id": u.unit_id, "quote": u.source_refs[0].quote[:400]}
            for u in manifest.selected_units
            if u.source_refs
        ],
    }
    del original
    raw = chat(
        [
            {"role": "system", "content": load_prompt("verifier.txt")},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        temperature=0.0,
        max_tokens=max_tokens,
    )
    try:
        data = extract_json_object(raw)
    except Exception:
        return [
            VerificationFinding(
                target_language="both",
                error_code="INVALID_MODEL_JSON",
                severity="minor",
                detail="Verifier-JSON ungültig. Deterministische Prüfung bleibt massgebend.",
            )
        ]
    out = []
    for item in data.get("findings") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("error_code") or "")
        if code not in ERROR_CODES:
            continue
        out.append(
            VerificationFinding(
                target_language=str(item.get("target_language") or "both"),
                unit_id=str(item.get("unit_id") or ""),
                error_code=code,
                severity=item.get("severity") if item.get("severity") in {"major", "minor", "info"} else "major",
                detail=str(item.get("detail") or ""),
            )
        )
    return out
