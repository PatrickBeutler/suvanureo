"""Form-first summaries: classify, retrieve locked references from Supabase, write DE and FR apart."""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import apertus
import db
from summary_form.classify import classify_decision, classify_text

log = logging.getLogger("summary_form")

_ROOT = Path(__file__).resolve().parents[2]
_VALIDATION = _ROOT / "translate" / "data" / "validation_cases.json"
_GLOSSARY = _ROOT / "translate" / "config" / "glossary.json"
_TOKEN = re.compile(r"[A-Za-zÀ-ÿ0-9]{4,}")

_STYLE = {
    "A": {
        "de": "Form A, Kernaussage. Genau ein kurzer Absatz, höchstens 280 Zeichen, zwei bis drei Sätze. Nur die Rechtsregel. Keine Fallgeschichte, keine Labels.",
        "fr": "Forme A, principe isolé. Exactement un court paragraphe, 280 caractères au plus, deux ou trois phrases. La règle seulement. Pas de récit du cas, pas d'étiquettes.",
    },
    "B": {
        "de": "Form B, Regel mit Fallbezug. Zwei Absätze: zuerst die übertragbare Regel und ihre Voraussetzungen, dann eine kurze Fallillustration.",
        "fr": "Forme B, règle avec illustration. Deux paragraphes: d'abord la règle transposable et ses conditions, puis une courte illustration par le cas.",
    },
    "C": {
        "de": "Form C, Fallnotiz. Drei bis fünf Absätze. Praxiswert: Methode, Zahlen, Behördenhandeln, Verfahrensausgang. Chronik, Streitpunkt, Ausgang vor Bundesgericht.",
        "fr": "Forme C, note de cas. Trois à cinq paragraphes. Valeur pratique: méthode, chiffres, acte de l'autorité, issue. Chronique, litige, issue au Tribunal fédéral.",
    },
}


def _validation_keys() -> set[str]:
    if not _VALIDATION.is_file():
        return set()
    keys = set()
    for row in json.loads(_VALIDATION.read_text(encoding="utf-8")):
        raw = str(row.get("id") or "")
        stem = raw.removeprefix("Export_")
        if "_" not in stem:
            continue
        head, year = stem.rsplit("_", 1)
        docket = f"{head}/{year}"
        keys.add(docket)
        keys.add("bger_" + stem)
    return keys


def _glossary(lang: str) -> str:
    if not _GLOSSARY.is_file():
        return ""
    lines = []
    for row in json.loads(_GLOSSARY.read_text(encoding="utf-8")).get("eintraege") or []:
        de, fr = row.get("de") or "", row.get("fr") or ""
        lines.append(f"- {de} → {fr}" if lang == "de" else f"- {fr} ← {de}")
    return "\n".join(lines)


def _tokens(text: str) -> set[str]:
    return {m.group(0).lower() for m in _TOKEN.finditer(text or "")}


def _references(decision_id: str, form: str, query_text: str) -> list[dict]:
    """Locked human summaries from Supabase. Same form scores higher. Validation cases stay out."""
    rows = db.query(
        "SELECT d.decision_id, d.docket_number, s.short_description_de AS de, s.short_description_fr AS fr "
        "FROM summaries s JOIN decisions d ON d.decision_id = s.decision_id "
        "WHERE s.summary_block IS TRUE AND coalesce(s.short_description_de, '') <> '' "
        "AND coalesce(s.short_description_fr, '') <> '' AND s.decision_id <> %s",
        (decision_id,),
    )
    banned = _validation_keys()
    query = _tokens(query_text)
    ranked = []
    for row in rows:
        if row["decision_id"] in banned or row["docket_number"] in banned:
            continue
        ref_form = classify_text(row["de"] or "").get("form")
        overlap = len(query & _tokens((row["de"] or "") + " " + (row["fr"] or "")))
        ranked.append((overlap + (3 if ref_form == form else 0), row, ref_form))
    ranked.sort(key=lambda item: item[0], reverse=True)
    picked = []
    for score, row, ref_form in ranked[:3]:
        if score <= 0:
            continue
        picked.append({"docket": row["docket_number"], "form": ref_form, "de": row["de"], "fr": row["fr"]})
    return picked


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;") + " …"


def manifest(decision: dict, form: str) -> str:
    """Shared selection for both writers. Only slices of the judgment, no target prose."""
    blocks = [("Titel", decision.get("title"), 400), ("Regeste", decision.get("regeste"), 1200)]
    if form == "A":
        blocks.append(("Tragende Erwägung", decision.get("erwaegungen"), 900))
    elif form == "B":
        blocks += [("Sachverhalt", decision.get("sachverhalt"), 900), ("Erwägung", decision.get("erwaegungen"), 900)]
    else:
        blocks += [
            ("Sachverhalt", decision.get("sachverhalt"), 1600),
            ("Erwägung", decision.get("erwaegungen"), 1600),
            ("Dispositiv", decision.get("dispositiv"), 700),
        ]
    lines = [f"Form {form}. Diese Stellen tragen den Beitrag. Nichts davon umformulieren, bevor du schreibst."]
    for label, text, limit in blocks:
        clipped = _clip(text, limit)
        if clipped:
            lines.append(f"\n[{label}]\n{clipped}")
    return "\n".join(lines)


def _examples_block(refs: list[dict], lang: str) -> str:
    if not refs:
        return "Keine Referenz derselben Form."
    chunks = []
    for ref in refs:
        text = ref["de"] if lang == "de" else ref["fr"]
        chunks.append(f"Beispiel {ref['docket']} (Form {ref['form']}):\n{(text or '').strip()}")
    return "\n\n".join(chunks)


def _messages(decision: dict, form: str, lang: str, refs: list[dict]) -> list[dict]:
    style = _STYLE[form][lang]
    language = "Deutsch" if lang == "de" else "Französisch"
    system = (
        f"Du schreibst einen redaktionellen Beitrag auf {language} für den Suva-Rechtsdienst. "
        f"{style} Schreibe unabhängig; übersetze nicht aus der anderen Sprache. "
        "Praxiswert vor der längsten Erwägung. Erfinde keine Normen, Beträge oder Daten. "
        "Keine BGE- oder ATF-Zitate. Antworte nur als JSON {\"text\": \"...\"}."
    )
    user = (
        f"{manifest(decision, form)}\n\nGlossar:\n{_glossary(lang) or '—'}\n\n"
        f"Referenzen:\n{_examples_block(refs, lang)}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _parse(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                return text
        else:
            return text
    if isinstance(data, dict):
        return str(data.get("text") or "").strip()
    return text


def _cap_form_a(text: str, limit: int = 280) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= limit:
        return text
    shielded = re.sub(r"\b(Art|Abs|al|ch|lit|Nr|n|cf)\.", lambda m: m.group(1) + "∯", text)
    out = ""
    for sentence in re.split(r"(?<=[.!?])\s+", shielded):
        sentence = sentence.replace("∯", ".")
        nxt = (out + " " + sentence).strip()
        if out and len(nxt) > limit:
            break
        if not out and len(sentence) > limit:
            return sentence[:limit].rsplit(" ", 1)[0].rstrip(" ,;")
        out = nxt
    if len(out) >= 40:
        return out
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;")


def _write(decision: dict, form: str, lang: str, refs: list[dict]) -> str:
    message = apertus.chat(_messages(decision, form, lang, refs), temperature=0.2, max_tokens=900)
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "".join(str(part.get("text") or "") if isinstance(part, dict) else str(part) for part in content)
    text = _parse(str(content))
    if form == "A":
        text = _cap_form_a(text)
    return text


def summarise(decision: dict, config: dict | None = None, examples: list[dict] | None = None) -> dict | None:
    """Contract used by summary_service: {'de', 'fr', 'author'} or None."""
    del examples
    if not apertus.configured():
        log.warning("Apertus is not configured; summary form engine idle")
        return None
    override = str((config or {}).get("form") or "").strip().upper()
    judged = classify_decision(decision)
    form = override if override in ("A", "B", "C") else judged["form"]
    query = " ".join(decision.get(key) or "" for key in ("title", "regeste", "sachverhalt"))
    refs = _references(decision.get("decision_id") or "", form, query)
    with ThreadPoolExecutor(max_workers=2) as pool:
        de_f = pool.submit(_write, decision, form, "de", refs)
        fr_f = pool.submit(_write, decision, form, "fr", refs)
        de, fr = de_f.result(), fr_f.result()
    if not de or not fr:
        raise RuntimeError(
            f"Leere Zusammenfassung für {decision.get('docket_number') or decision.get('decision_id')} (Form {form})"
        )
    if form == "A" and len(de) < 40:
        raise RuntimeError(f"Form A zu kurz für {decision.get('docket_number')}")
    log.info("Summary %s form=%s (%s) refs=%s", decision.get("docket_number"), form, judged["confidence"], len(refs))
    return {"de": de, "fr": fr, "author": apertus.model_name(), "form": form, "form_reason": judged["reason"]}
