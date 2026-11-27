"""V9 orchestration. V8 stays in pipeline.py and is not overwritten."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from .extractor import extract_case, source_hash
from .llm import chat_completion
from .manifest import apply_manual, build_manifest
from .reference_index import validation_ids
from .retriever import retrieve
from .schemas import LanguageDraft, RetrievalHit, Segment, SelectionManifest, Unit, VerificationFinding
from .selector import select_units
from .verifier import cross_lingual, deterministic_findings, semantic_findings
from .writer_de import write_de
from .writer_fr import write_fr

ROOT = Path(__file__).resolve().parents[1]
Chat = Callable[..., str]


class CallMeter:
    def __init__(self, fn: Chat) -> None:
        self.fn = fn
        self.calls = 0
        self.chars_in = 0
        self.chars_out = 0

    def __call__(self, messages: list[dict[str, str]], **kwargs: Any) -> str:
        self.calls += 1
        self.chars_in += sum(len(m.get("content") or "") for m in messages)
        out = self.fn(messages, **kwargs)
        self.chars_out += len(out or "")
        return out


def load_v9_config() -> dict[str, Any]:
    return json.loads((ROOT / "config" / "suva_v9.json").read_text(encoding="utf-8"))


def glossary_block(lang: str) -> str:
    path = ROOT / "config" / "glossary.json"
    if not path.is_file():
        return ""
    rows = json.loads(path.read_text(encoding="utf-8")).get("eintraege") or []
    lines = []
    for row in rows:
        de, fr = row.get("de", ""), row.get("fr", "")
        if lang == "de":
            lines.append(f"- {de} → {fr}")
        else:
            lines.append(f"- {fr} ← {de}")
    return "\n".join(lines)


def _docket(text: str) -> str:
    m = re.search(r"\b(\d[A-Z]_\d+/\d{4})\b", text or "")
    return m.group(1) if m else ""


def _export_id(filename: str) -> str:
    stem = Path(filename or "").stem
    stem = re.sub(r"_ORIGINAL$", "", stem, flags=re.I)
    return stem


def prepare(
    *,
    original_text: str,
    filename: str = "",
    praxisfrage: str = "",
    chat: Chat | None = None,
) -> dict[str, Any]:
    if not (original_text or "").strip():
        raise ValueError("Kein Originalurteil.")
    cfg = load_v9_config()
    budget = int(cfg.get("model", {}).get("context_char_budget") or 100000)
    extracted = extract_case(original_text)
    if extracted["quote_errors"]:
        raise RuntimeError("Extractor-Zitate stimmen nicht mit dem Original überein.")
    export_id = _export_id(filename)
    if export_id in validation_ids():
        # Validation cases may be summarised, but never retrieved as references.
        pass
    hits = retrieve(
        original_text=original_text,
        export_id=export_id,
        source_sha256=extracted["source_hash"],
        docket=_docket(original_text),
    )
    units = [Unit(**u) for u in extracted["units"]]
    context_mode = "full"
    if len(original_text) > budget:
        context_mode = "segment_based"
    model_cfg = cfg.get("model") or {}
    selection = select_units(
        units=units,
        hits=hits,
        original_text=original_text if context_mode == "full" else _segment_packet(extracted),
        praxisfrage=praxisfrage,
        rules=cfg.get("editorial_rules") or [],
        chat=chat,
        temperature=float(model_cfg.get("temperature_selector") or 0.05),
        max_tokens=int(model_cfg.get("max_tokens_selector") or 2200),
    )
    manifest = build_manifest(
        source_hash=extracted["source_hash"],
        source_language=extracted["source_language"],
        units=units,
        selection=selection,
        hits=hits,
        context_mode=context_mode,
    )
    return {
        "pipeline_version": "v9",
        "source_hash": extracted["source_hash"],
        "source_language": extracted["source_language"],
        "source_chars": extracted["source_chars"],
        "docket": _docket(original_text),
        "export_id": export_id,
        "segments": extracted["segments"],
        "units": extracted["units"],
        "retrieval": [h.model_dump() for h in hits],
        "manifest": manifest.model_dump(),
        "selection_mode": selection.get("mode"),
        "context_mode": context_mode,
    }


def _segment_packet(extracted: dict) -> str:
    """Full segments, not a silent head/tail cut. Used only above the char budget."""
    parts = []
    for seg in extracted["segments"]:
        parts.append(f"[{seg['segment_id']}]\n{seg['text']}")
    return "\n\n".join(parts)


def _writer_source(original_text: str, prepared: dict, manifest: SelectionManifest) -> str:
    if manifest.context_mode != "segment_based":
        return original_text
    wanted = set()
    for unit in manifest.selected_units:
        for ref in unit.source_refs:
            wanted.add(ref.segment_id)
    chunks = []
    for seg in prepared["segments"]:
        segment = Segment(**seg)
        if segment.segment_id in wanted or segment.kind == "dispositive":
            chunks.append(segment.text)
    if not chunks:
        raise RuntimeError("CONTEXT_BUDGET: keine vollständigen Segmente für die Auswahl.")
    return "\n\n".join(chunks)


def generate(
    *,
    original_text: str,
    filename: str = "",
    praxisfrage: str = "",
    manifest: dict | None = None,
    languages: list[str] | None = None,
    retrieval: list[dict] | None = None,
    chat: Chat | None = None,
    include_semantic: bool | None = None,
) -> dict[str, Any]:
    started = time.time()
    cfg = load_v9_config()
    meter = CallMeter(chat or chat_completion)
    if manifest is not None:
        prepared_now = prepare(
            original_text=original_text,
            filename=filename,
            praxisfrage=praxisfrage,
            chat=None,
        )
        current = SelectionManifest(**manifest)
        if retrieval:
            prepared_now["retrieval"] = retrieval
    else:
        prepared_now = prepare(
            original_text=original_text,
            filename=filename,
            praxisfrage=praxisfrage,
            chat=meter,
        )
        current = SelectionManifest(**prepared_now["manifest"])
    langs = languages or ["de", "fr"]
    source_for_writers = _writer_source(original_text, prepared_now, current)
    hits = [RetrievalHit(**h) for h in prepared_now["retrieval"]]
    rules = cfg.get("editorial_rules") or []
    model_cfg = cfg.get("model") or {}
    temp = float(model_cfg.get("temperature_writer") or 0.2)
    max_tokens = int(model_cfg.get("max_tokens_writer") or 2200)

    drafts: dict[str, dict] = {}

    def _run(lang: str, *, force_full_text: bool = False) -> tuple[str, dict]:
        writer = write_de if lang == "de" else write_fr
        return lang, writer(
            original_text=source_for_writers,
            manifest=current,
            hits=hits,
            glossary_block=glossary_block(lang),
            rules=rules,
            chat=meter,
            temperature=temp,
            max_tokens=max_tokens,
            force_full_text=force_full_text,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(_run, lang) for lang in langs]
        for fut in futs:
            lang, draft = fut.result()
            drafts[lang] = draft

    # One automatic rewrite if the model copied the JSON example ("notice" / too short).
    for lang in list(drafts):
        if drafts[lang].get("empty"):
            _, rewritten = _run(lang, force_full_text=True)
            rewritten["repairs"] = int(drafts[lang].get("repairs") or 0) + 1
            drafts[lang] = rewritten

    def _collect_findings() -> list[VerificationFinding]:
        out: list[VerificationFinding] = []
        for lang, draft in drafts.items():
            if draft.get("invalid_json"):
                out.append(
                    VerificationFinding(
                        target_language=lang,
                        error_code="INVALID_MODEL_JSON",
                        severity="minor",
                        detail="Writer lieferte kein JSON. Text wurde trotzdem übernommen.",
                    )
                )
            out.extend(
                deterministic_findings(
                    original=original_text,
                    manifest=current,
                    text=draft.get("text") or "",
                    language=lang,
                    coverage=draft.get("coverage") or [],
                )
            )
        if "de" in drafts and "fr" in drafts:
            out.extend(
                cross_lingual(
                    current,
                    drafts["de"].get("text") or "",
                    drafts["fr"].get("text") or "",
                    coverage_de=drafts["de"].get("coverage") or [],
                    coverage_fr=drafts["fr"].get("coverage") or [],
                )
            )
        return out

    findings = _collect_findings()
    auto_corrected: list[str] = []
    max_repairs = int(cfg.get("verifier", {}).get("max_repairs_per_language") or 1)

    # Automatic correction first; do not leave raw findings for the user to interpret.
    for lang in list(drafts):
        own = [f for f in findings if f.target_language == lang and f.severity == "major"]
        if not own or max_repairs < 1:
            continue
        writer = write_de if lang == "de" else write_fr
        repaired = writer(
            original_text=source_for_writers,
            manifest=current,
            hits=hits,
            glossary_block=glossary_block(lang),
            rules=rules,
            chat=meter,
            repair_findings=[f.model_dump() for f in own],
            own_draft=drafts[lang].get("text") or "",
            temperature=temp,
            max_tokens=max_tokens,
            force_full_text=bool(drafts[lang].get("empty")),
        )
        if repaired.get("empty") and not drafts[lang].get("empty"):
            # Keep the better previous draft if the repair collapsed.
            continue
        drafts[lang] = repaired
        drafts[lang]["repairs"] = int(drafts[lang].get("repairs") or 0) + 1
        auto_corrected.append(lang)
        still = deterministic_findings(
            original=original_text,
            manifest=current,
            text=repaired.get("text") or "",
            language=lang,
            coverage=repaired.get("coverage") or [],
        )
        findings = [f for f in findings if f.target_language not in {lang, "both"}] + still

    if "de" in drafts and "fr" in drafts:
        findings = [f for f in findings if f.target_language != "both"]
        findings.extend(
            cross_lingual(
                current,
                drafts["de"].get("text") or "",
                drafts["fr"].get("text") or "",
                coverage_de=drafts["de"].get("coverage") or [],
                coverage_fr=drafts["fr"].get("coverage") or [],
            )
        )

    do_semantic = cfg.get("verifier", {}).get("semantic", True) if include_semantic is None else include_semantic
    if (
        do_semantic
        and "de" in drafts
        and "fr" in drafts
        and not drafts["de"].get("empty")
        and not drafts["fr"].get("empty")
    ):
        findings.extend(
            semantic_findings(
                original=original_text,
                manifest=current,
                text_de=drafts["de"].get("text") or "",
                text_fr=drafts["fr"].get("text") or "",
                chat=meter,
                max_tokens=int(model_cfg.get("max_tokens_verifier") or 1200),
            )
        )

    status = "ok"
    if any(f.severity == "major" for f in findings):
        status = "needs_review"
    elif auto_corrected:
        status = "auto_corrected"

    result = {
        "pipeline_version": "v9",
        "status": status,
        "auto_corrected": auto_corrected,
        "source_hash": prepared_now["source_hash"],
        "manifest": current.model_dump(),
        "retrieval": prepared_now["retrieval"],
        "text_de": drafts.get("de", {}).get("text", ""),
        "text_fr": drafts.get("fr", {}).get("text", ""),
        "coverage_de": drafts.get("de", {}).get("coverage", []),
        "coverage_fr": drafts.get("fr", {}).get("coverage", []),
        "drafts": {
            lang: LanguageDraft(
                text=draft.get("text") or "",
                coverage=draft.get("coverage") or [],
                repairs=int(draft.get("repairs") or 0),
                status="needs_review" if any(f.target_language == lang and f.severity == "major" for f in findings) else "ok",
            ).model_dump()
            for lang, draft in drafts.items()
        },
        "findings": [f.model_dump() for f in findings],
        "llm_calls": meter.calls,
        "chars_in": meter.chars_in,
        "chars_out": meter.chars_out,
        "seconds": round(time.time() - started, 2),
        "context_mode": current.context_mode,
    }
    _write_log(result, filename)
    return result


def _write_log(result: dict, filename: str) -> None:
    out = ROOT / "outputs" / "v9_runs"
    out.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\-]+", "_", filename or result["source_hash"][:12])[:80]
    payload = {
        "pipeline_version": "v9",
        "filename": filename,
        "source_hash": result["source_hash"],
        "model": __import__("os").environ.get("LLM_NAME", ""),
        "llm_calls": result["llm_calls"],
        "chars_in": result["chars_in"],
        "chars_out": result["chars_out"],
        "seconds": result["seconds"],
        "status": result["status"],
        "context_mode": result["context_mode"],
        "retrieval_ids": [h.get("export_id") for h in result["retrieval"]],
        "manifest": result["manifest"],
        "text_de": result["text_de"],
        "text_fr": result["text_fr"],
        "findings": result["findings"],
    }
    (out / f"{safe}_{result['source_hash'][:8]}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def regenerate_language(
    *,
    original_text: str,
    manifest: dict,
    language: str,
    hits: list[dict] | None = None,
    chat: Chat | None = None,
) -> dict[str, Any]:
    """Regenerate one language. The other draft is not an input."""
    if language not in {"de", "fr"}:
        raise ValueError("Sprache muss de oder fr sein.")
    meter = CallMeter(chat or chat_completion)
    current = SelectionManifest(**manifest)
    retrieval = [RetrievalHit(**h) for h in (hits or [])]
    cfg = load_v9_config()
    writer = write_de if language == "de" else write_fr
    draft = writer(
        original_text=original_text,
        manifest=current,
        hits=retrieval,
        glossary_block=glossary_block(language),
        rules=cfg.get("editorial_rules") or [],
        chat=meter,
    )
    if draft.get("empty"):
        draft = writer(
            original_text=original_text,
            manifest=current,
            hits=retrieval,
            glossary_block=glossary_block(language),
            rules=cfg.get("editorial_rules") or [],
            chat=meter,
            force_full_text=True,
        )
    findings = deterministic_findings(
        original=original_text,
        manifest=current,
        text=draft.get("text") or "",
        language=language,
        coverage=draft.get("coverage") or [],
    )
    auto_corrected = False
    majors = [f for f in findings if f.severity == "major"]
    if majors and not draft.get("empty"):
        repaired = writer(
            original_text=original_text,
            manifest=current,
            hits=retrieval,
            glossary_block=glossary_block(language),
            rules=cfg.get("editorial_rules") or [],
            chat=meter,
            repair_findings=[f.model_dump() for f in majors],
            own_draft=draft.get("text") or "",
            force_full_text=False,
        )
        if not repaired.get("empty"):
            draft = repaired
            auto_corrected = True
            findings = deterministic_findings(
                original=original_text,
                manifest=current,
                text=draft.get("text") or "",
                language=language,
                coverage=draft.get("coverage") or [],
            )
    return {
        "language": language,
        "text": draft.get("text") or "",
        "coverage": draft.get("coverage") or [],
        "findings": [f.model_dump() for f in findings],
        "llm_calls": meter.calls,
        "empty": bool(draft.get("empty")),
        "auto_corrected": auto_corrected,
        "status": "needs_review" if any(f.severity == "major" for f in findings) else ("auto_corrected" if auto_corrected else "ok"),
    }


def update_manifest_selection(
    manifest: dict,
    units: list[dict],
    *,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
) -> dict:
    current = SelectionManifest(**manifest)
    parsed_units = [Unit(**u) for u in units]
    apply_manual(current, parsed_units, include=include, exclude=exclude)
    return current.model_dump()
