"""
V9 summaries for SUMMARY_ENGINE=summary_v9:summarise.

One decision's full text goes through the colleague's pipeline
(select passages, write German and French, verify). The result is
{"de", "fr", "author"}. summary_service stores it and never overwrites
a locked summary.

The pipeline lives in translate/src and is loaded under the name suva_v9
so it does not collide with this folder. Model calls use apertus.py
(APERTUS_BASE_URL, APERTUS_API_KEY, APERTUS_MODEL).
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from pathlib import Path

import apertus

log = logging.getLogger("summary_v9")

_PKG = "suva_v9"
_TRANSLATE_SRC = Path(__file__).resolve().parents[1] / "translate" / "src"


def _load_pipeline():
    if _PKG not in sys.modules:
        init = _TRANSLATE_SRC / "__init__.py"
        spec = importlib.util.spec_from_file_location(
            _PKG,
            init,
            submodule_search_locations=[str(_TRANSLATE_SRC)],
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"V9 package not found at {_TRANSLATE_SRC}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[_PKG] = module
        spec.loader.exec_module(module)
    return importlib.import_module(f"{_PKG}.pipeline_v9")


def _chat(messages: list[dict], **kwargs) -> str:
    """Adapter: V9 expects the assistant text, apertus.chat returns the message dict."""
    message = apertus.chat(
        messages,
        temperature=float(kwargs.get("temperature", 0.2)),
        max_tokens=int(kwargs.get("max_tokens") or 1500),
    )
    content = message.get("content") or ""
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
            else:
                parts.append(str(part))
        content = "".join(parts)
    return str(content).strip()


def summarise(decision: dict, config: dict, examples: list[dict]) -> dict | None:
    """Return {'de', 'fr', 'author'}, or None when Apertus is not configured.

    `config` and `examples` belong to the summary_service contract. V9 reads
    translate/config/suva_v9.json and retrieves its own reference articles.
    A decision with no text, or an empty model answer, raises so the backlog
    counts that case as failed and continues with the next one.
    """
    del config, examples
    if not apertus.configured():
        log.warning("Apertus is not configured; summary engine idle")
        return None
    text = (decision.get("full_text") or "").strip()
    if not text:
        raise ValueError(f"Decision {decision.get('decision_id')} has no full text")
    docket = str(decision.get("docket_number") or "")
    pipeline = _load_pipeline()
    result = pipeline.generate(
        original_text=text,
        filename=docket,
        praxisfrage=(decision.get("title") or "").strip(),
        chat=_chat,
    )
    de = (result.get("text_de") or "").strip()
    fr = (result.get("text_fr") or "").strip()
    wrong = [
        f.get("target_language") or "?"
        for f in (result.get("findings") or [])
        if f.get("error_code") == "WRONG_LANGUAGE" and f.get("severity") == "major"
    ]
    if wrong:
        raise RuntimeError(
            f"Zusammenfassung für {docket or decision.get('decision_id')} hat die falsche Sprache "
            f"({', '.join(sorted(set(wrong)))}) und wurde nicht gespeichert."
        )
    if not de or not fr:
        raise RuntimeError(
            f"V9 returned an empty article for {docket or decision.get('decision_id')} "
            f"(status={result.get('status')})"
        )
    log.info(
        "Summary %s status=%s calls=%s seconds=%s",
        docket or decision.get("decision_id"),
        result.get("status"),
        result.get("llm_calls"),
        result.get("seconds"),
    )
    return {"de": de, "fr": fr, "author": apertus.model_name()}
