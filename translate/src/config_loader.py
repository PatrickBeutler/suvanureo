from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "suva_zusammenfassung.json"


def judgements_dir() -> Path:
    """Local judgements/ or shared parent judgements/ (e.g. suvanureo/translate)."""
    local = ROOT / "judgements"
    if local.is_dir() and any(local.glob("*_ORIGINAL.txt")):
        return local
    parent = ROOT.parent / "judgements"
    if parent.is_dir() and any(parent.glob("*_ORIGINAL.txt")):
        return parent
    return local


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def reload_config() -> dict[str, Any]:
    load_config.cache_clear()
    return load_config()


UNIFIED_FORM_ID = "beitrag"
_LEGACY_FORM_IDS = {"kernaussage", "fallnotiz", "regel_mit_fallbezug"}


def resolve_form_id(form_id: str | None) -> str:
    """Map legacy three-way labels onto the unified Beitrag."""
    fid = (form_id or "").strip() or UNIFIED_FORM_ID
    if fid in _LEGACY_FORM_IDS:
        return UNIFIED_FORM_ID
    return fid


def get_beitragsform(config: dict[str, Any], form_id: str | None = None) -> dict[str, Any]:
    forms = config["beitragsformen"]
    fid = resolve_form_id(form_id)
    if fid not in forms:
        if UNIFIED_FORM_ID in forms:
            return forms[UNIFIED_FORM_ID]
        raise KeyError(f"Unknown beitragsform: {form_id}")
    return forms[fid]


def active_prompts(
    form: dict[str, Any],
    toggle_overrides: dict[str, bool] | None = None,
) -> list[str]:
    """Collect prompt strings for toggles that are on (override > default)."""
    overrides = toggle_overrides or {}
    prompts: list[str] = []
    for gruppe in form.get("gruppen", []):
        for toggle in gruppe.get("toggles", []):
            tid = toggle["id"]
            on = overrides[tid] if tid in overrides else bool(toggle.get("default"))
            if on and toggle.get("prompt"):
                prompts.append(toggle["prompt"])
    return prompts


def default_toggles(form: dict[str, Any]) -> dict[str, bool]:
    out: dict[str, bool] = {}
    for gruppe in form.get("gruppen", []):
        for toggle in gruppe.get("toggles", []):
            out[toggle["id"]] = bool(toggle.get("default"))
    return out


def glossar_block(config: dict[str, Any], lang: str, *, compact: bool = True) -> str:
    """Prefer unambiguous / locked terms when compact (faster prompts)."""
    lines = []
    for e in config.get("glossar", {}).get("eintraege", []):
        if compact and not (e.get("unambiguous") or e.get("locked") or e.get("typ")):
            continue
        de, fr = e.get("de", ""), e.get("fr", "")
        if lang == "de":
            lines.append(f"- {de}" + (f" → {fr}" if fr else ""))
        else:
            lines.append(f"- {fr}" + (f" ← {de}" if de else ""))
    return "\n".join(lines)


def save_form_defaults(form_id: str, toggles: dict[str, bool]) -> dict[str, Any]:
    """Persist toggle defaults for a beitragsform into the JSON config."""
    data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    fid = resolve_form_id(form_id)
    form = data["beitragsformen"][fid]
    for gruppe in form.get("gruppen", []):
        for toggle in gruppe.get("toggles", []):
            if toggle.get("locked"):
                continue
            tid = toggle["id"]
            if tid in toggles:
                toggle["default"] = bool(toggles[tid])
    CONFIG_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    reload_config()
    return data
