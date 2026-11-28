"""Two-step Suva triage: an R-rule sets relevant, everything else is asked of Apertus."""

from __future__ import annotations

import json
import os
import re

from bger.llm import apertus
from bger.triage.rules import display_ids, excerpt, fold, word_hit

PROMPT_ID = "classify-1"
SECTION_FIELDS = {
    "parties": "rubrum",
    "subject": "title",
    "considerations": "erwaegungen",
    "disposition": "dispositiv",
    "full_text": "full_text",
}
SECTION_CAPS = {"parties": 1800, "subject": 800, "considerations": 7000, "disposition": 1600}
SECTION_LABELS = {
    "parties": "Parteien",
    "subject": "Gegenstand",
    "considerations": "Erwägungen",
    "disposition": "Dispositiv",
    "full_text": "Ganzer Text",
}
_JSON_OBJECT = re.compile(r"\{.*\}", re.S)


def gateway_model(size: str) -> str:
    """8B or 70B derived from APERTUS_MODEL, so the triage choice does not change the app model."""
    base = os.environ.get("APERTUS_MODEL", "")
    if size == "70b":
        return re.sub(r"8([Bb])", r"70\1", base, count=1)
    return re.sub(r"70([Bb])", r"8\1", base, count=1)


def active_version(config: dict) -> dict:
    versions = config.get("versions") or []
    active = config.get("active")
    for version in versions:
        if version.get("id") == active:
            return version
    if not versions:
        raise ValueError("Triage configuration has no version")
    return versions[-1]


def _section(decision: dict, scope: str) -> str | None:
    raw = decision.get(SECTION_FIELDS[scope])
    if raw is None or not str(raw).strip():
        return None
    return str(raw)


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip()


def evaluate_rules(decision: dict, rules: list[dict]) -> list[dict]:
    """One result per rule: matched, not_matched, or unknown when its section is missing."""
    folded_sections: dict[str, str | None] = {}
    results = []
    for rule, display_id in zip(rules, display_ids(rules)):
        scope = rule.get("scope") if rule.get("scope") in SECTION_FIELDS else "full_text"
        if scope not in folded_sections:
            text = _section(decision, scope)
            folded_sections[scope] = fold(text) if text is not None else None
        folded = folded_sections[scope]
        terms = [t.strip() for t in (rule.get("terms") or []) if str(t).strip()]
        if not rule.get("active", True) or not terms:
            results.append({"id": display_id, "status": "not_matched", "detail": rule.get("title") or "", "excerpt": ""})
            continue
        if folded is None:
            results.append({"id": display_id, "status": "unknown", "detail": rule.get("title") or "", "excerpt": ""})
            continue
        hit_term = next((term for term in terms if word_hit(folded, fold(term))), None)
        if not hit_term:
            results.append({"id": display_id, "status": "not_matched", "detail": rule.get("title") or "", "excerpt": ""})
            continue
        results.append({
            "id": display_id,
            "status": "matched",
            "detail": rule.get("reason") or rule.get("title") or "",
            "excerpt": excerpt(_section(decision, scope) or "", hit_term),
        })
    return results


def _rule_decision(decision: dict, version: dict, checked: list[dict]) -> dict:
    matched = [rule for rule, row in zip(version.get("rules") or [], checked) if row["status"] == "matched" and rule.get("group") == "R"]
    quotes = []
    for row in checked:
        if row["id"].startswith("R") and row["status"] == "matched" and row["excerpt"] and len(quotes) < 2:
            quotes.append({"location": row["id"], "quote": row["excerpt"]})
    subject = (_section(decision, "subject") or "").strip()
    return {
        "classify_label": "relevant",
        "classify_source": "rule",
        "classify_issue": subject[:240],
        "classify_reason": " ".join(rule.get("reason") or rule.get("title") or "" for rule in matched).strip(),
        "classify_evidence": quotes,
        "classify_rules": checked,
        "classify_model": None,
        "classify_prompt": PROMPT_ID,
        "classify_error": None,
        "classify_rules_version": version.get("id"),
    }


def _packet(decision: dict) -> tuple[str, bool]:
    """The four blocks, or the whole text when that package is shorter than 1500 characters."""
    blocks = []
    for scope, limit in SECTION_CAPS.items():
        text = _section(decision, scope) or ""
        blocks.append((SECTION_LABELS[scope], _clip(text, limit) if text else ""))
    package_length = sum(len(text) for _, text in blocks)
    full = _section(decision, "full_text") or ""
    if package_length < 1500 and full:
        body = _clip(full, 9000)
        shortened = len(body) < len(full)
    else:
        if not _section(decision, "considerations") and full:
            blocks.append(("Ganzer Text", _clip(full, 7000)))
        body = "\n\n".join(f"{label}:\n{text}" if text else f"{label}:\n" for label, text in blocks).strip()
        shortened = len(body) < len(full)
    if shortened:
        body = body.rstrip() + "\n\nDer Text ist gekürzt."
    return body, shortened


def _hits_text(checked: list[dict]) -> str:
    lines = []
    for row in checked:
        line = f"{row['id']}: {row['status']}"
        if row.get("detail"):
            line += f" — {row['detail']}"
        if row.get("excerpt"):
            line += f"\nAuszug: {row['excerpt']}"
        lines.append(line)
    return "\n".join(lines)


def _parse_answer(content: str) -> dict | None:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = _JSON_OBJECT.search(text)
        if not match:
            return None
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict) or data.get("label") not in ("review", "irrelevant"):
        return None
    evidence = []
    for item in (data.get("evidence") or [])[:2]:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or "").strip()
        if not quote:
            continue
        location = item.get("location")
        evidence.append({"location": None if location in (None, "", "null") else str(location), "quote": quote})
    return {
        "label": data["label"],
        "issue": str(data.get("issue") or "").strip(),
        "reason": str(data.get("reason") or "").strip(),
        "evidence": evidence,
    }


def _ask(version: dict, checked: list[dict], body: str) -> tuple[dict | None, str]:
    messages = [
        {"role": "system", "content": version.get("prompt") or ""},
        {"role": "user", "content": f"Vorprüfung:\n{_hits_text(checked)}\n\n{body}"},
    ]
    model = gateway_model(version.get("model") or "8b")
    last_error = ""
    for _ in (1, 2):
        try:
            message = apertus.chat(messages, temperature=0, max_tokens=1200, model=model)
        except apertus.ApertusError as exc:
            last_error = str(exc)
            continue
        parsed = _parse_answer(message.get("content") or "")
        if parsed:
            return parsed, ""
        last_error = "Ungültige Antwort"
    return None, last_error or "Ungültige Antwort"


def classify_decision(decision: dict, config: dict) -> dict:
    """Classify one decision. Does not read or write the database."""
    version = active_version(config)
    rules = version.get("rules") or []
    checked = evaluate_rules(decision, rules)
    if any(row["id"].startswith("R") and row["status"] == "matched" for row in checked):
        return _rule_decision(decision, version, checked)
    base = {
        "classify_rules": checked,
        "classify_model": (version.get("model") or "8b"),
        "classify_prompt": PROMPT_ID,
        "classify_rules_version": version.get("id"),
        "classify_source": "apertus",
    }
    if not _section(decision, "full_text"):
        return {
            **base,
            "classify_label": "review",
            "classify_issue": "",
            "classify_reason": "Der Urteilstext fehlt.",
            "classify_evidence": [],
            "classify_model": None,
            "classify_error": "Urteilstext fehlt",
        }
    body, _shortened = _packet(decision)
    parsed, error = _ask(version, checked, body)
    if not parsed:
        return {
            **base,
            "classify_label": "review",
            "classify_issue": "",
            "classify_reason": "Die Einstufung ist fehlgeschlagen und braucht eine Prüfung.",
            "classify_evidence": [],
            "classify_error": error,
        }
    return {
        **base,
        "classify_label": parsed["label"],
        "classify_issue": parsed["issue"],
        "classify_reason": parsed["reason"],
        "classify_evidence": parsed["evidence"],
        "classify_error": None,
    }
