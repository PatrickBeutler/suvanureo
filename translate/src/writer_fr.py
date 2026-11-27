"""French writer. Never receives a German draft."""

from __future__ import annotations

import json
from typing import Callable

from .draft_parse import parse_writer_draft
from .extractor import load_prompt
from .manifest import manifest_for_prompt
from .schemas import RetrievalHit, SelectionManifest

Chat = Callable[..., str]


def build_messages(
    *,
    original_text: str,
    manifest: SelectionManifest,
    hits: list[RetrievalHit],
    glossary_block: str,
    rules: list[str],
    repair_findings: list[dict] | None = None,
    own_draft: str = "",
    force_full_text: bool = False,
) -> list[dict[str, str]]:
    examples = [
        {"id": h.export_id, "fr": h.reference_fr[:900], "why": h.reasons}
        for h in hits
    ]
    payload = {
        "manifest": manifest_for_prompt(manifest),
        "editorial_rules": rules,
        "glossary": glossary_block,
        "reference_examples_fr": examples,
        "original": original_text,
    }
    if repair_findings:
        payload["repair"] = {
            "own_draft": own_draft,
            "findings": repair_findings,
        }
    wrong_language = any((f or {}).get("error_code") == "WRONG_LANGUAGE" for f in (repair_findings or []))
    if wrong_language:
        payload["instruction"] = (
            "La version précédente n'est pas en français. "
            "Réécris la notice complète en français et ne recopie aucune phrase de l'original."
        )
    elif force_full_text:
        payload["instruction"] = (
            "La réponse précédente était trop courte ou invalide. "
            "Le champ text doit contenir la notice française complète, pas un mot d'exemple."
        )
    return [
        {"role": "system", "content": load_prompt("writer_fr.txt")},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


def write_fr(
    *,
    original_text: str,
    manifest: SelectionManifest,
    hits: list[RetrievalHit],
    glossary_block: str,
    rules: list[str],
    chat: Chat,
    repair_findings: list[dict] | None = None,
    own_draft: str = "",
    temperature: float = 0.2,
    max_tokens: int = 2200,
    force_full_text: bool = False,
) -> dict:
    messages = build_messages(
        original_text=original_text,
        manifest=manifest,
        hits=hits,
        glossary_block=glossary_block,
        rules=rules,
        repair_findings=repair_findings,
        own_draft=own_draft,
        force_full_text=force_full_text,
    )
    raw = chat(messages, temperature=temperature, max_tokens=max_tokens)
    return parse_writer_draft(raw)
