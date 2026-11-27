"""Form A/B/C before any summary is written. Deterministic, no model call."""

from __future__ import annotations

import json
import re
from pathlib import Path

RULES_FILE = Path(__file__).with_name("form_rules.json")

_SUVA = r"(?:Suva|SUVA|CNA|INSAI|Caisse nationale suisse d'assurance en cas d'accidents|Schweizerische Unfallversicherungsanstalt)"
_PARTY = re.compile(
    rf"(?:gegen|contre|contro).{{0,120}}{_SUVA}|{_SUVA}.{{0,80}}(?:Beschwerdegegner|intim[ée]e|ricorrente|ricorso)",
    re.I,
)
_SUVA_ANY = re.compile(_SUVA, re.I)
_TA1 = re.compile(r"\bTA\s*1\b|Taggeldansatz|tables?\s+d['’]indemnisation|tabell[ae]\s+di\s+indennizzo", re.I)
_LSE = re.compile(r"\bLSE\b|Liste der Schäden|liste des séquelles|elenco delle sequelle", re.I)
_TAGGELD = re.compile(r"Taggeld|indemnité journalière|indennità giornaliera", re.I)
_INTEGRITAET = re.compile(r"Integritätsentschädigung|Integrität|atteinte à l['’]intégrité|indennità per menomazione", re.I)
_INVALIDITAET = re.compile(r"Invalidenrente|rente d['’]invalidité|rendita d['’]invalidità", re.I)
_SCHADEN = re.compile(r"Schadenminderung|obligation de diminuer le dommage|riduzione del danno", re.I)
_HILFLOS = re.compile(r"Hilflosenentschädigung|allocation pour impotent|assegno per grandi invalidi", re.I)
_UNFALL = re.compile(r"unfallähnlich|lésion corporelle assimilée|infortunio analogo", re.I)
_RUECK = re.compile(r"Rückweisung|renvoyée?|renvoi\b|rinvio", re.I)
_DEF = re.compile(
    r"gilt als|ist zu verstehen|setzt voraus, dass|s['’]entend|au sens de|si intende|è da intendersi",
    re.I,
)
_VERFAHREN = re.compile(
    r"Beschwerdefrist|qualité pour recourir|legittimazione a ricorrere|unzulässig|irrecevable|inammissibile",
    re.I,
)
_KAUSAL = re.compile(r"natürlichen Kausalität|adäquaten Kausalität|causalité naturelle|causalité adéquate|nesso di causalità", re.I)
_MONEY = re.compile(r"\bCHF\b|\bFr\.\b|%|Prozent|pour cent|per cento|\b\d{1,3}(?:['’]\d{3})+\b", re.I)
_DATE = re.compile(
    r"\b\d{1,2}\.?\s+(?:Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember|"
    r"janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre|"
    r"gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre)\b",
    re.I,
)


def load_rules() -> dict:
    return json.loads(RULES_FILE.read_text(encoding="utf-8"))


def features(text: str) -> dict[str, bool]:
    """Boolean signals the hard rules and the score read."""
    raw = text or ""
    money = len(_MONEY.findall(raw))
    dates = len(_DATE.findall(raw))
    return {
        "suva_ist_partei": bool(_PARTY.search(raw)),
        "suva_erwaehnt": bool(_SUVA_ANY.search(raw)),
        "ta1": bool(_TA1.search(raw)),
        "lse": bool(_LSE.search(raw)),
        "taggeld": bool(_TAGGELD.search(raw)),
        "integritaet": bool(_INTEGRITAET.search(raw)),
        "invaliditaet": bool(_INVALIDITAET.search(raw)),
        "schadenminderung": bool(_SCHADEN.search(raw)),
        "hilflosigkeit": bool(_HILFLOS.search(raw)),
        "unfallaehnlich": bool(_UNFALL.search(raw)),
        "rueckweisung": bool(_RUECK.search(raw)),
        "dichte_fallsignale": money + dates >= 6,
        "definitions_oder_geltungsregel": bool(_DEF.search(raw)),
        "verfahrensfalle_leitsatz": bool(_VERFAHREN.search(raw)),
        "kausal_medizin": bool(_KAUSAL.search(raw)),
    }


def _on(flags: dict, name: str) -> bool:
    return bool(flags.get(name))


def classify_text(text: str, rules: dict | None = None) -> dict:
    """Return form A, B or C, plus confidence, reason and the feature flags."""
    rules = rules or load_rules()
    flags = features(text)
    for rule in rules.get("hard") or []:
        if all(_on(flags, name) for name in rule.get("if") or []):
            if any(_on(flags, name) for name in rule.get("unless") or []):
                continue
            return {
                "form": rule["form"],
                "confidence": "hoch",
                "reason": rule.get("reason") or "hard",
                "source": "hard",
                "features": flags,
            }
    scores = {"A": 0, "B": 0, "C": 0}
    for rule in rules.get("score") or []:
        if not _on(flags, rule.get("if")):
            continue
        for form in ("A", "B", "C"):
            scores[form] += int(rule.get(form) or 0)
    best = max(scores.values())
    winners = [form for form, score in scores.items() if score == best]
    if len(winners) == 1 and best > 0:
        form = winners[0]
        margin = best - max(score for key, score in scores.items() if key != form)
        confidence = "mittel" if margin >= 2 else "niedrig"
        reason = "Score " + ", ".join(f"{key}={value}" for key, value in scores.items())
        source = "score"
    else:
        if flags["definitions_oder_geltungsregel"] and not flags["ta1"] and not flags["dichte_fallsignale"]:
            form, reason = "A", "Gleichstand: Definitionsregel ohne TA1 und ohne Falldichte"
        else:
            form, reason = rules.get("default") or "C", "Gleichstand, Standardfallnotiz"
        confidence = "niedrig"
        source = "tie"
    return {"form": form, "confidence": confidence, "reason": reason, "source": source, "scores": scores, "features": flags}


def classify_decision(decision: dict, rules: dict | None = None) -> dict:
    parts = [
        decision.get("title"), decision.get("regeste"), decision.get("rubrum"),
        decision.get("sachverhalt"), decision.get("erwaegungen"), decision.get("dispositiv"),
        decision.get("full_text"),
    ]
    return classify_text("\n".join(p for p in parts if p), rules)
