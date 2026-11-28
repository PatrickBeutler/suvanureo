"""Folded whole-word search for the Suva triage rules."""

from __future__ import annotations

import re

SCOPES = ("parties", "subject", "considerations", "disposition", "full_text")
GROUPS = ("R", "K")

_FOLD = str.maketrans({
    "ä": "a", "ö": "o", "ü": "u", "é": "e", "è": "e", "ê": "e",
    "à": "a", "â": "a", "û": "u", "ô": "o", "ç": "c",
    "Ä": "a", "Ö": "o", "Ü": "u", "É": "e", "È": "e", "Ê": "e",
    "À": "a", "Â": "a", "Û": "u", "Ô": "o", "Ç": "c",
})
def fold(text: str) -> str:
    """Lower case and fold the accents the rules compare on."""
    return (text or "").lower().translate(_FOLD)


def word_hit(folded_text: str, folded_term: str) -> re.Match | None:
    term = folded_term.strip()
    if not term:
        return None
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", folded_text)


def excerpt(original: str, term: str, radius: int = 90) -> str:
    """A short slice of the original text around the first whole-word hit."""
    if not original or not term:
        return ""
    match = word_hit(fold(original), fold(term))
    if not match:
        return ""
    start = max(0, match.start() - radius)
    end = min(len(original), match.end() + radius)
    snippet = " ".join(original[start:end].split())
    if start > 0:
        snippet = "…" + snippet
    if end < len(original):
        snippet = snippet + "…"
    return snippet


def display_ids(rules: list[dict]) -> list[str]:
    """R1, R2, … and K1, K2, … follow the order inside each group."""
    counts = {"R": 0, "K": 0}
    ids = []
    for rule in rules:
        group = rule.get("group") if rule.get("group") in GROUPS else "K"
        counts[group] += 1
        ids.append(f"{group}{counts[group]}")
    return ids
