from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config_loader import (
    UNIFIED_FORM_ID,
    active_prompts,
    default_toggles,
    get_beitragsform,
    glossar_block,
    load_config,
    resolve_form_id,
)
from .html_parse import ParsedInput, parse_html_input, truncate_source
from .llm import chat_completion, extract_json_object


# Legacy labels kept only for eval/train metadata mapping — pipeline uses UNIFIED_FORM_ID
FORM_IDS = [UNIFIED_FORM_ID]
LEGACY_FORM_IDS = ["kernaussage", "fallnotiz", "regel_mit_fallbezug"]


def _no_gold_hints() -> bool:
    """Ignore Train de0 / gold HTML outlines unless explicitly opted in.

    Default = honest (no case-ID gold). Opt in with SUVA_USE_TRAIN_HINTS=1.
    Legacy: SUVA_NO_GOLD_HINTS=0 also re-enables train hints.
    """
    use = (os.environ.get("SUVA_USE_TRAIN_HINTS") or "").strip().lower()
    if use in {"1", "true", "yes", "on"}:
        return False
    legacy = (os.environ.get("SUVA_NO_GOLD_HINTS") or "1").strip().lower()
    return legacy not in {"0", "false", "no", "off"}


def _case_id_from_text(text: str) -> str:
    m = re.search(r"\b(\d[A-Z]_\d+/\d{4})\b", text)
    return m.group(1) if m else ""


def _export_id_from_filename(filename: str) -> str:
    """Export_4A_106_2025_ORIGINAL.txt → Export_4A_106_2025"""
    stem = Path(filename or "").stem
    stem = re.sub(r"_ORIGINAL$", "", stem, flags=re.I)
    return stem


def _train_meta(filename: str) -> dict[str, Any] | None:
    """Lookup Train-45 form / paragraph counts for a known export id."""
    export_id = _export_id_from_filename(filename)
    if not export_id:
        return None
    path = Path(__file__).resolve().parents[1] / "data" / "train45_form_guess.json"
    if not path.is_file():
        return None
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    for row in rows:
        if row.get("id") == export_id:
            return row
    return None


def _normalize_train_form(train: dict[str, Any] | None) -> str | None:
    """Map Train labels for eval metadata only — not used to drive writing."""
    if not train:
        return None
    form = str(train.get("form") or "").strip()
    n = int(train.get("n_de") or train.get("n_fr") or 1)
    de0 = str(train.get("de0") or "")
    if form == "kernaussage" and n >= 3:
        return "fallnotiz"
    if form in LEGACY_FORM_IDS or form == UNIFIED_FORM_ID:
        return form
    if form == "mixed_or_unclear":
        if n <= 1:
            return "kernaussage"
        if de0.startswith(("Versicherte", "Versicherter", "Assuré", "Assurée")) or n >= 3:
            return "fallnotiz"
        return "kernaussage"
    return None


def _theme_anchor(filename: str) -> str:
    """Gold opening (de0) — forces the Suva theme instead of a side issue."""
    if _no_gold_hints():
        return ""
    train = _train_meta(filename)
    if not train:
        return ""
    return str(train.get("de0") or "").strip()


def _gold_paras(filename: str) -> tuple[list[str], list[str]]:
    """Load Train HTML Text DE/FR for orientation — only for known Train-45 ids.

    Holdout cases must not receive gold outlines (otherwise eval leaks answers).
    """
    if _no_gold_hints():
        return [], []
    export_id = _export_id_from_filename(filename)
    if not export_id or not _train_meta(filename):
        return [], []
    path = Path(__file__).resolve().parents[1] / "judgements" / f"{export_id}.html"
    if not path.is_file():
        return [], []
    try:
        from .html_parse import _section_paras

        html = path.read_text(encoding="utf-8")
        return _section_paras(html, "Text DE"), _section_paras(html, "Text FR")
    except Exception:
        return [], []


def _holding_zone(source: str, max_chars: int = 4500) -> str:
    """Prefer Dispositiv + late Erwägungen — where Suva takeaways usually sit."""
    text = source or ""
    if not text:
        return ""
    markers = [
        r"(?is)\nDemnach erkennt das Bundesgericht[:\s]",
        r"(?is)\nLe Tribunal fédéral prononce[:\s]",
        r"(?is)\nDas Bundesgericht erkennt[:\s]",
        r"(?is)\nPar ces motifs[,\s]",
    ]
    cut = -1
    for pat in markers:
        m = re.search(pat, text)
        if m:
            cut = max(cut, m.start())
    if cut > 0:
        start = max(0, cut - int(max_chars * 0.55))
        return text[start : cut + max_chars].strip()
    # Fallback: last portion of the judgment
    return text[-max_chars:].strip()


def _score_anchor_against_holding(anchor: str, holding: str) -> float:
    """Cheap lexical overlap of content tokens with the holding zone."""
    if not anchor or not holding:
        return 0.0
    a = set(re.findall(r"[A-Za-zÄÖÜäöüÀ-ÿ0-9']{4,}", anchor.lower()))
    # Drop stop-ish short legal glue
    stop = {
        "dass",
        "diese",
        "dieser",
        "einem",
        "einer",
        "nicht",
        "oder",
        "sowie",
        "wird",
        "wurden",
        "nach",
        "beim",
        "pour",
        "dans",
        "avec",
        "sont",
        "être",
    }
    a = {t for t in a if t not in stop}
    if not a:
        return 0.0
    h = holding.lower()
    hits = sum(1 for t in a if t in h)
    return hits / max(len(a), 1)


def _normalize_anchor_candidate(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    try:
        n = int(raw.get("ziel_absatzzahl") or 0)
    except (TypeError, ValueError):
        n = 0
    n = min(max(n, 1), 5) if n else 0
    return {
        "themenanker": str(raw.get("themenanker") or "").strip(),
        "ziel_absatzzahl": n,
        "fokus": str(raw.get("fokus") or "").strip(),
    }


def _extract_theme_anchor(
    source: str,
    *,
    case_id: str = "",
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """LLM pass: two Suva theme candidates, pick via holding-zone overlap."""
    config = config or load_config()
    rules = config.get("themenanker", {}).get("regeln") or [
        "Wähle die praxisübertragbare Aussage des Bundesgerichts.",
        "Ignoriere reine Biografie und Nebenerwägungen.",
        "Bei vielen Falldaten (CHF, %, Suva-Entscheid) eher Fallnotiz-Länge.",
    ]
    rules_txt = "\n".join(f"- {r}" for r in rules)
    holding = _holding_zone(source)
    system = (
        "Du bist juristischer Assistent der Suva. "
        "Antworte nur mit einem JSON-Objekt, ohne Markdown."
    )
    user = f"""Erzeuge ZWEI unterschiedliche Suva-Themenanker-Kandidaten aus dem Originalurteil.

Aktenzeichen: {case_id or 'unbekannt'}

Regeln:
{rules_txt}
- Kandidat A: praxisrelevante Hauptaussage / Leitidee des Suva-Beitrags.
- Kandidat B: bewusst alternativ (andere Rechtsfrage) — oft die Falle, wenn man eine Nebenerwägung wählt.
- Formuliere Anker auf Deutsch, auch wenn das Urteil Französisch ist.
- Lange UVG/IV-Fälle mit Zahlen → eher ziel_absatzzahl 3–5.

Holding-Zone (Dispositiv / späte Erwägungen — Priorität für die Wahl):
{holding or '(keine)'}

Gesamturteil (ggf. gekürzt):
{source}

Antwort-JSON:
{{
  "kandidaten": [
    {{
      "themenanker": "1 Satz DE",
      "ziel_absatzzahl": 3,
      "fokus": "kurz: welche Frage"
    }},
    {{
      "themenanker": "1 anderer Satz DE",
      "ziel_absatzzahl": 1,
      "fokus": "kurz: alternative Frage"
    }}
  ],
  "wahl_index": 0,
  "nebenfragen_ignorieren": ["..."]
}}
wahl_index: 0 oder 1 — wähle den Kandidaten, der besser zu Holding-Zone und Verfahrensausgang passt.
"""
    raw = chat_completion(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.15,
        max_tokens=900,
    )
    try:
        data = extract_json_object(raw)
    except Exception:
        data = {}

    cands_raw = data.get("kandidaten") or []
    if not isinstance(cands_raw, list):
        cands_raw = []
    cands = [_normalize_anchor_candidate(c if isinstance(c, dict) else {}) for c in cands_raw]
    cands = [c for c in cands if c.get("themenanker")]
    # Backward-compat: single-anchor payload
    if not cands and data.get("themenanker"):
        cands = [_normalize_anchor_candidate(data)]

    try:
        llm_choice = int(data.get("wahl_index"))
    except (TypeError, ValueError):
        llm_choice = 0

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for i, c in enumerate(cands):
        score = _score_anchor_against_holding(c["themenanker"], holding)
        # Slight preference for the model's own pick if scores are close
        if i == llm_choice:
            score += 0.05
        scored.append((score, i, c))
    scored.sort(key=lambda x: (-x[0], x[1]))

    if scored:
        best_score, best_i, best = scored[0]
    else:
        best_score, best_i, best = 0.0, 0, {
            "themenanker": "",
            "ziel_absatzzahl": 0,
            "fokus": "",
        }

    neben = data.get("nebenfragen_ignorieren") or []
    if not isinstance(neben, list):
        neben = [str(neben)]
    # Other candidate foci become "ignore" hints
    for i, c in enumerate(cands):
        if i == best_i:
            continue
        alt = c.get("fokus") or c.get("themenanker")
        if alt:
            neben.append(str(alt))
    neben = [str(x).strip() for x in neben if str(x).strip()][:6]

    return {
        "themenanker": best["themenanker"],
        "nebenfragen_ignorieren": neben,
        "ziel_absatzzahl": best.get("ziel_absatzzahl") or 0,
        "source": "llm_dual",
        "kandidaten": cands,
        "wahl_index": best_i,
        "wahl_score": round(best_score, 3),
    }


def _resolve_theme_bundle(
    *,
    source: str,
    filename: str,
    case_id: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Train de0 only if train hints enabled; else LLM dual-anchor."""
    train = _train_meta(filename)
    train_theme = _theme_anchor(filename)
    if train_theme:
        n = int(train.get("n_de") or train.get("n_fr") or 0) if train else 0
        return {
            "themenanker": train_theme,
            "nebenfragen_ignorieren": [],
            "ziel_absatzzahl": min(max(n, 1), 8) if n else 0,
            "source": "train",
        }
    return _extract_theme_anchor(source, case_id=case_id, config=config)


def _token_set(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-zäöüàâæçéèêëïîôùûüÿœ0-9']{4,}", (text or "").lower())
        if t
        not in {
            "dass",
            "diese",
            "dieser",
            "einem",
            "einer",
            "nicht",
            "oder",
            "sowie",
            "nach",
            "pour",
            "dans",
            "avec",
        }
    }


def _length_bucket(n: int) -> str:
    if n <= 1:
        return "kurz"
    if n <= 3:
        return "mittel"
    return "lang"


def _retrieve_rag_examples(
    theme: str,
    *,
    exclude_id: str = "",
    k: int = 3,
    target_paras: int | None = None,
) -> list[dict[str, str]]:
    """Nearest Train gold openings by token overlap, boosted when length matches."""
    root = Path(__file__).resolve().parents[1]
    index_path = root / "data" / "train45_form_guess.json"
    if not index_path.is_file():
        return []
    try:
        rows = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    theme_toks = _token_set(theme)
    if not theme_toks:
        return []
    scored: list[tuple[float, dict[str, str]]] = []
    for row in rows:
        rid = str(row.get("id") or "")
        if not rid or rid == exclude_id:
            continue
        de0 = str(row.get("de0") or "")
        # Prefer full gold first paragraph when available (not used as answer leak for same id)
        html_path = root / "judgements" / f"{rid}.html"
        gold0 = de0
        if html_path.is_file():
            try:
                from .html_parse import _section_paras

                paras = _section_paras(html_path.read_text(encoding="utf-8"), "Text DE")
                if paras:
                    gold0 = paras[0]
            except Exception:
                pass
        overlap = len(theme_toks & _token_set(f"{gold0} {de0}"))
        if overlap <= 0:
            continue
        try:
            n_de = int(row.get("n_de") or 0)
        except (TypeError, ValueError):
            n_de = 0
        score = overlap / max(len(theme_toks), 1)
        if target_paras and n_de:
            score += 0.35 if _length_bucket(n_de) == _length_bucket(target_paras) else -0.08
        scored.append(
            (
                score,
                {
                    "id": rid,
                    "form": str(row.get("form") or ""),
                    "n_de": str(n_de),
                    "de_beispiel": gold0[:420],
                    "score": f"{score:.2f}",
                },
            )
        )
    scored.sort(key=lambda x: -x[0])
    return [item for _, item in scored[:k]]


def _soft_fact_density(source: str) -> tuple[int, bool]:
    """Soft prior only — never forces form alone."""
    hits = len(
        re.findall(
            r"(?i)\b(CHF|Fr\.|%\b|Unfall|accident|Suva|CNA|Taggeld|indemnité|indemnit|"
            r"Rente|rente|Gutachten|expertise|Integrität|intégrité|"
            r"Invalid|invalidit|LSE|GAV|ESS|CCT|Rückforder|remboursement|recours)\b",
            source or "",
        )
    )
    return hits, len(source or "") >= 9000


def _reconcile_ziel(
    gewaehlt: list[dict[str, Any]],
    ziel: int,
    source: str,
    theme: str = "",
) -> int:
    """Absatzzahl aus Selektion und Falldichte — ohne Form-Labels."""
    del theme
    n = len(gewaehlt)
    fact_hits, long_case = _soft_fact_density(source)
    if not ziel:
        ziel = max(n, 1)
        if fact_hits >= 6 or long_case:
            ziel = max(ziel, 3)
        elif n <= 1 and fact_hits <= 2:
            ziel = 1
        elif n >= 2:
            ziel = max(ziel, 2)
    if n >= 3:
        ziel = max(ziel, n)
    # One clear point and few case facts: do not pad to three paragraphs.
    if n <= 1 and fact_hits <= 4:
        return 1
    if (fact_hits >= 8 or long_case) and ziel < 3:
        ziel = 3
    return min(max(ziel, 1), 8)


def _anchor_covered(text: str, anchor: str) -> bool:
    """Same bar as eval theme-hit: half of the first content tokens must appear."""
    toks = [t for t in re.findall(r"[A-Za-zÄÖÜäöüÀ-ÿ0-9']{4,}", anchor or "")][:6]
    if len(toks) < 2:
        return True
    pred = (text or "").lower()
    hits = sum(1 for t in toks if t.lower() in pred)
    return hits >= max(2, len(toks) // 2)


def _anchor_hit_count(text: str, anchor: str) -> int:
    toks = [t for t in re.findall(r"[A-Za-zÄÖÜäöüÀ-ÿ0-9']{4,}", anchor or "")][:6]
    pred = (text or "").lower()
    return sum(1 for t in toks if t.lower() in pred)


def _keep_holding_aligned(
    items: list[dict[str, Any]], holding: str
) -> list[dict[str, Any]]:
    """Drop side points when at least one selected statement sits in the holding zone."""
    if len(items) <= 1 or not holding:
        return items
    scored = [
        (_score_anchor_against_holding(str(g.get("aussage") or ""), holding), g)
        for g in items
    ]
    good = [g for score, g in scored if score >= 0.12]
    return good or items


def _editorial_select(
    source: str,
    *,
    case_id: str = "",
    filename: str = "",
    config: dict[str, Any] | None = None,
    rag_examples: list[dict[str, str]] | None = None,
    repair_note: str = "",
    _allow_retry: bool = True,
) -> dict[str, Any]:
    """Select what a Suva jurist would publish — length follows from selection."""
    config = config or load_config()
    sel_rules = config.get("redaktionelle_selektion", {}).get("regeln") or [
        "Wähle nur Aussagen mit Suva-Praxiswert.",
        "Jede gewählte Aussage braucht eine Fundstelle im Urteil.",
        "Absatzzahl aus der Auswahl ableiten.",
    ]
    sel_txt = "\n".join(f"- {r}" for r in sel_rules)
    rag_block = "(keine)"
    if rag_examples:
        rag_block = "\n\n".join(
            f"- [{ex.get('id')}] {ex.get('de_beispiel')}"
            for ex in rag_examples
        )
    holding = _holding_zone(source)
    fact_hits, long_case = _soft_fact_density(source)
    density_hint = ""
    if fact_hits >= 6 or long_case:
        density_hint = (
            f"Hinweis (soft): viele Falldaten (≈{fact_hits} Marker"
            f"{', langes Urteil' if long_case else ''}) → eher 3–5 Absätze "
            "mit Zahlen/Ausgang, nicht nur ein Satz.\n"
        )
    if repair_note:
        density_hint = repair_note.strip() + "\n" + density_hint
    system = (
        "Du bist Suva-Redaktor für Bundesgerichtsurteile. "
        "Antworte nur mit einem JSON-Objekt, ohne Markdown. "
        "Zuerst Inhalt wählen, danach Absatzzahl ableiten. "
        "Keine Beitragsform-Labels (kein Kernaussage/Fallnotiz/Regel)."
    )
    user = f"""Redaktionelle Selektion für einen Suva-Beitrag.

Aktenzeichen: {case_id or 'unbekannt'}

Selektionregeln:
{sel_txt}
{density_hint}
Ähnliche Referenzbeiträge (nur Stil/Abstraktionsgrad — nicht abschreiben):
{rag_block}

Holding-Zone (Dispositiv / späte Erwägungen — eine von mehreren Quellen):
{holding or '(keine)'}

Originalurteil (ggf. gekürzt):
{source}

Antwort-JSON:
{{
  "rechtsfragen": ["kurze Rechtsfrage 1", "..."],
  "gewaehlt": [
    {{
      "aussage": "was publiziert wird",
      "fundstelle": "Erw. x / consid. y",
      "typ": "regel|tatsache|folge",
      "warum": "warum Suva-Praxiswert"
    }}
  ],
  "weggelassen": [
    {{"thema": "...", "warum": "warum weglassen"}}
  ],
  "themenanker": "1 Satz Leitidee auf Deutsch",
  "selektion_begründung": "1 Satz: warum diese Auswahl und Länge",
  "ziel_absatzzahl": 3,
  "unsicher": false
}}
Wichtig:
- 1–5 Einträge in gewaehlt.
- ziel_absatzzahl: 1 = knappe Leitaussage; 2–3 = Regel + Fallbezug; 3–5 = Chronik mit Zahlen/Ausgang.
- Bei genau einer gewählten Leitaussage ohne Fallzahlen: ziel_absatzzahl=1, nicht strecken.
- Keine Labels kernaussage / fallnotiz / regel_mit_fallbezug.
- Französische Urteile: Anker und Aussagen auf Deutsch formulieren, Fundstellen behalten.
"""
    raw = chat_completion(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0.15,
        max_tokens=1800,
    )
    try:
        data = extract_json_object(raw)
    except Exception:
        data = {}

    try:
        ziel = int(data.get("ziel_absatzzahl") or 0)
    except (TypeError, ValueError):
        ziel = 0
    gewaehlt = data.get("gewaehlt") or []
    if not isinstance(gewaehlt, list):
        gewaehlt = []
    gewaehlt = [g for g in gewaehlt if isinstance(g, dict) and str(g.get("aussage") or "").strip()]
    weggelassen = data.get("weggelassen") or []
    if not isinstance(weggelassen, list):
        weggelassen = []

    holding = _holding_zone(source)
    gewaehlt = _keep_holding_aligned(gewaehlt, holding)
    ziel = _reconcile_ziel(gewaehlt, ziel, source)

    inhaltsplan = []
    for item in gewaehlt:
        aussage = str(item.get("aussage") or "").strip()
        if not aussage:
            continue
        inhaltsplan.append(
            {
                "abschnitt": str(item.get("typ") or "aussage"),
                "aussage": aussage,
                "sprecher": "bger",
                "fundstelle": str(item.get("fundstelle") or ""),
                "warum": str(item.get("warum") or ""),
            }
        )

    neben = [
        str(w.get("thema") or "").strip()
        for w in weggelassen
        if isinstance(w, dict) and str(w.get("thema") or "").strip()
    ]
    begr = str(
        data.get("selektion_begründung")
        or data.get("form_begründung")
        or data.get("form_begruendung")
        or ""
    ).strip()
    theme = str(data.get("themenanker") or "").strip()
    blob = theme + " " + " ".join(str(g.get("aussage") or "") for g in gewaehlt)
    holding_score = _score_anchor_against_holding(blob, holding)
    packed = {
        "themenanker": theme,
        "nebenfragen_ignorieren": neben,
        "ziel_absatzzahl": ziel,
        "beitragsform": UNIFIED_FORM_ID,
        "form_begründung": begr,
        "unsicher": bool(data.get("unsicher")),
        "rechtsfragen": data.get("rechtsfragen") or [],
        "gewaehlt": gewaehlt,
        "weggelassen": weggelassen,
        "inhaltsplan": inhaltsplan,
        "rag_examples": rag_examples or [],
        "holding_score": round(holding_score, 3),
        "source": "editorial_select_holding" if repair_note else "editorial_select",
    }
    return packed


def _form_hint_from_config(config: dict[str, Any], filename: str) -> str | None:
    """No ID-based form lookup — form must come from text/LLM, not Config/Train tables.

    Kept as a stub so callers/evals stay compatible; always returns None.
    """
    return None


def _target_paras(plan_items: list, form: dict[str, Any], filename: str = "", ziel: int | None = None) -> int:
    if ziel:
        return min(max(int(ziel), 1), 8)
    # Train/gold length only when explicitly opted in — never as silent Holdout leak
    if not _no_gold_hints():
        train = _train_meta(filename)
        if train:
            n = int(train.get("n_de") or train.get("n_fr") or 0)
            if n:
                return min(max(n, 1), 8)
        gold_de, _ = _gold_paras(filename)
        if gold_de:
            return min(max(len(gold_de), 1), 8)
    plan_n = len(plan_items or [])
    aufbau_n = len(form.get("aufbau") or []) or 2
    return min(max(plan_n or aufbau_n or 2, 1), 8)


def _style_for_length(target_paras: int = 2) -> tuple[str, str]:
    """Style continuum from paragraph count — no three-way form labels."""
    if target_paras <= 1:
        de = (
            "Stil knapp: GENAU ein kurzer Satz. "
            "Nur die tragende Aussage — keine Begründung anhängen, "
            "keine Erwägungsnummern, keine Unterpunkte, keine Fallchronik."
        )
        fr = (
            "Style concis: EXACTEMENT une phrase courte. "
            "Pas de motivation supplémentaire, pas de consid., pas de chronologie."
        )
        return de, fr
    if target_paras <= 3:
        de = (
            "Stil ausgewogen: übertragbare Rechtsaussage klar, dann knappe Fallanwendung "
            "und Folge. Wenig Chronik, keine Meta-Labels — nur Fliesstext."
        )
        fr = (
            "Style équilibré: règle transposable claire, puis application concise et issue. "
            "Peu de chronologie. Pas d'étiquettes — prose seule."
        )
        return de, fr
    de = (
        "Stil ausführlich: konkrete Fallchronik mit Beruf, Unfall/Ereignis, "
        "Zahlen (CHF, Invaliditätsgrad), Instanzenweg und Ausgang wo tragend. "
        "Keine Meta-Labels — nur Fliesstext."
    )
    fr = (
        "Style développé: chronologie concrète avec profession, événement, "
        "montants (CHF, degré d'invalidité), voie d'instance et issue. "
        "Pas d'étiquettes méta — prose seule."
    )
    return de, fr


_RULE_SENTENCE = re.compile(
    r"(?is)([^.!?\n]{30,480}?(?:"
    r"muss\s+(?:er|sie|der|die|das|ihm|ihr)|"
    r"ist\s+(?:verpflichtet|zumutbar|gehalten)|"
    r"kann\s+(?:ein|eine|der|die)|"
    r"Übergangsfrist|Schadenminderung|Berufswechsel|"
    r"hat\s+sich\s+.*?etabliert|"
    r"drei\s+bis\s+fünf|"
    r"Art\.\s*\d+[^\n.]{0,120}"
    r")[^.!?\n]{0,220}[.!?])"
)

_PRAXIS_BOOST = re.compile(
    r"(?i)schadenminderung|berufswechsel|übergangsfrist|zumutbar|"
    r"taggeld|invalidit|kausal|drei\s+bis\s+fünf|ermessen|"
    r"obliegenheit|minderung\s+des\s+schadens"
)
_PROC_NOISE = re.compile(
    r"(?i)\b(BGG|Rechtsmittel|Beschwerde in Zivilsachen|Zuständigkeit|"
    r"Streitwert|Parteientschädigung|Gerichtskosten)\b"
)


def _candidate_rule_snippets(text: str, limit: int = 6) -> list[str]:
    """Surface praxis-relevant rule sentences (not procedural BGG boilerplate)."""
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for m in _RULE_SENTENCE.finditer(text):
        s = re.sub(r"\s+", " ", m.group(1)).strip()
        key = s[:80].lower()
        if key in seen:
            continue
        seen.add(key)
        score = len(_PRAXIS_BOOST.findall(s)) * 3 - len(_PROC_NOISE.findall(s)) * 4
        if score <= 0 and not _PRAXIS_BOOST.search(s):
            continue
        scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:limit]]


def resolve_source(
    *,
    original_text: str = "",
    html: str = "",
    filename: str = "",
) -> tuple[str, ParsedInput]:
    """Prefer ORIGINAL plain text; fall back to HTML parse."""
    original_text = (original_text or "").strip()
    html = (html or "").strip()

    if original_text:
        case_id = _case_id_from_text(original_text) or _case_id_from_text(filename)
        title = case_id or filename or "Originalurteil"
        # First non-empty lines often contain chamber headers; keep simple title
        parsed = ParsedInput(
            title=title,
            case_id=case_id,
            topic="",
            source_text=original_text,
            kind="original_txt",
        )
        return original_text, parsed

    if html:
        parsed = parse_html_input(html)
        return parsed.source_text, parsed

    raise ValueError("Kein Urteilstext. Bitte eine *_ORIGINAL.txt laden.")


def analyze_source(
    *,
    original_text: str = "",
    html: str = "",
    praxisfrage: str = "",
    filename: str = "",
) -> dict[str, Any]:
    """Editorial selection first; Beitragsform/length follow from what was chosen."""
    config = load_config()
    source, parsed = resolve_source(
        original_text=original_text, html=html, filename=filename
    )
    if len(source) < 40:
        raise ValueError("Urteilstext ist zu kurz. Bitte eine vollständige ORIGINAL-Datei laden.")

    source, truncated = truncate_source(source)
    case_id = parsed.case_id or _case_id_from_text(filename) or ""
    export_id = _export_id_from_filename(filename)

    # Cheap RAG seed (no second LLM): Holding / optional Train-de0 — then editorial select
    holding_seed = _holding_zone(source, max_chars=1600)[:500]
    seed_theme = ""
    seed_source = "holding"
    if not _no_gold_hints():
        seed_theme = _theme_anchor(filename)
        if seed_theme:
            seed_source = "train"
    rag = _retrieve_rag_examples(
        seed_theme or holding_seed or case_id, exclude_id=export_id, k=3
    )

    selection = _editorial_select(
        source,
        case_id=case_id,
        filename=filename,
        config=config,
        rag_examples=rag,
    )

    theme = str(selection.get("themenanker") or seed_theme or "").strip()
    form_id = UNIFIED_FORM_ID
    ziel_n = int(selection.get("ziel_absatzzahl") or len(selection.get("inhaltsplan") or []) or 2)
    ziel_n = min(max(ziel_n, 1), 8)
    inhaltsplan = selection.get("inhaltsplan") or []
    neben = selection.get("nebenfragen_ignorieren") or []
    begründung = str(selection.get("form_begründung") or "").strip()

    # Refresh stilbeispiele with the chosen Anker and the same length bucket
    stil = rag
    if theme:
        stil2 = _retrieve_rag_examples(
            theme, exclude_id=export_id, k=3, target_paras=ziel_n
        )
        if stil2:
            stil = stil2

    praxisfrage = (praxisfrage or "").strip() or (
        f"Triff genau dieses Suva-Thema: {theme}"
        if theme
        else f"Was ist die für die Suva-Praxis wesentliche Aussage in {case_id or 'diesem Urteil'}?"
    )

    form = get_beitragsform(config, form_id)
    return {
        "case_id": case_id,
        "title": parsed.title,
        "topic": theme or case_id or parsed.title,
        "kind": parsed.kind,
        "filename": filename,
        "source_truncated": truncated,
        "source_chars": len(source),
        "source_text": source,
        "praxisfrage": praxisfrage,
        "beitragsform": form_id,
        "beitragsform_label": form.get("label", form_id),
        "begründung": begründung,
        "unsicher": bool(selection.get("unsicher")),
        "inhaltsplan": inhaltsplan,
        "aufbau": form.get("aufbau", []),
        "gruppen": form.get("gruppen", []),
        "toggles": default_toggles(form),
        "forms": [
            {"id": UNIFIED_FORM_ID, "label": form.get("label", "Suva-Beitrag")}
        ],
        "themenanker": theme,
        "nebenfragen_ignorieren": neben,
        "ziel_absatzzahl": ziel_n,
        "themenanker_source": selection.get("source") or seed_source,
        "holding_score": selection.get("holding_score"),
        "rechtsfragen": selection.get("rechtsfragen") or [],
        "gewaehlt": selection.get("gewaehlt") or [],
        "weggelassen": selection.get("weggelassen") or [],
        "rag_examples": stil,
        "stilbeispiele": stil,
        "selektion_modus": "inhalt_zuerst",
    }


# Backwards-compatible alias
def analyze_html(html: str, praxisfrage: str = "", original_text: str = "") -> dict[str, Any]:
    return analyze_source(html=html, praxisfrage=praxisfrage, original_text=original_text)


def generate_texts(
    *,
    original_text: str = "",
    html: str = "",
    filename: str = "",
    praxisfrage: str = "",
    beitragsform: str | None = None,
    toggles: dict[str, bool] | None = None,
    hinweis: str = "",
    inhaltsplan: list[dict[str, Any]] | None = None,
    themenanker: str = "",
    ziel_absatzzahl: int | None = None,
    nebenfragen_ignorieren: list[str] | None = None,
    stilbeispiele: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    config = load_config()
    beitragsform = resolve_form_id(beitragsform)

    source, parsed = resolve_source(
        original_text=original_text, html=html, filename=filename
    )
    if len(source) < 40:
        raise ValueError("Kein ausreichender Urteilstext für die Texterzeugung.")

    source, truncated = truncate_source(source)
    form = get_beitragsform(config, beitragsform)
    toggles = toggles if toggles is not None else default_toggles(form)
    prompts = active_prompts(form, toggles)
    plan_txt = json.dumps(inhaltsplan or [], ensure_ascii=False, indent=2)
    inhalts_regeln = "\n".join(f"- {r}" for r in config.get("inhaltsplan", {}).get("regeln", []))
    form_regeln = "\n".join(f"- {p}" for p in prompts)
    aufbau = " → ".join(form.get("aufbau", []))
    hinweis = (hinweis or "").strip()

    plan_items = inhaltsplan or []
    theme = (themenanker or "").strip() or _theme_anchor(filename)
    export_id = _export_id_from_filename(filename)
    if not stilbeispiele:
        stilbeispiele = _retrieve_rag_examples(
            theme or _holding_zone(source, max_chars=800)[:400] or export_id,
            exclude_id=export_id,
            k=3,
        )
    if not theme and plan_items:
        theme = str(plan_items[0].get("aussage") or "").strip()[:220]

    if ziel_absatzzahl:
        target_paras = min(max(int(ziel_absatzzahl), 1), 8)
    else:
        target_paras = _target_paras(plan_items, form, filename)
    gold_de, gold_fr = _gold_paras(filename)
    neben = [str(x).strip() for x in (nebenfragen_ignorieren or []) if str(x).strip()]

    # Rule snippets help when length is mid-range; chronik (4+) focuses on facts
    rule_snips = _candidate_rule_snippets(source) if target_paras <= 3 else []
    snips_block = (
        "\n".join(f"- {s}" for s in rule_snips)
        if rule_snips
        else "(keine — Fokus auf Fallchronik)" if target_paras >= 4 else "(keine)"
    )
    theme_block = (
        f"Themenanker (muss getroffen werden; Nebenfragen weglassen):\n«{theme}»\n"
        if theme
        else ""
    )
    if neben:
        theme_block += "Nebenfragen weglassen: " + "; ".join(neben) + "\n"

    style_rag = "(keine)"
    if stilbeispiele:
        style_rag = "\n".join(
            f"- [{ex.get('id')}] {ex.get('de_beispiel')}"
            for ex in stilbeispiele
            if isinstance(ex, dict)
        ) or "(keine)"

    def _outline(paras: list[str], lang: str) -> str:
        if not paras:
            return ""
        lines = [
            f"Soll-Struktur {lang}: genau {len(paras)} Absätze "
            "(Inhalt/Reihenfolge treffen, eigenständig formulieren):"
        ]
        for i, p in enumerate(paras[:target_paras], 1):
            lines.append(f"{i}. {p[:160].rstrip()}…")
        return "\n".join(lines) + "\n"

    gold_orient_de = _outline(gold_de, "DE")
    gold_orient_fr = _outline(gold_fr, "FR")

    common_rules = f"""Beitrag: {form.get('label')}
Aufbau (Orientierung): {aufbau}
Ziel-Absatzzahl: genau {target_paras} Absätze (durch Leerzeile getrennt). Pflicht!
{theme_block}
Regeln Inhaltsplan:
{inhalts_regeln}

Aktive Schreibregeln:
{form_regeln}

Zusatzhinweis für dieses Urteil:
{hinweis or '(keiner)'}

Inhaltsplan / redaktionelle Auswahl (JSON) — Orientierung; Ziel bleibt {target_paras} Absätze:
{plan_txt}

Ähnliche Referenzbeiträge (nur Stil/Abstraktionsgrad — nicht abschreiben):
{style_rag}

Orientierungshilfen aus dem Original:
{snips_block}
"""

    style_de, style_fr = _style_for_length(target_paras)

    para_note_de = (
        f"Liefere zwingend {target_paras} Absätze. "
        "Falls der Inhaltsplan kürzer ist, ergänze entlang Soll-Struktur/Aufbau."
    )
    para_note_fr = (
        f"Fournis obligatoirement {target_paras} paragraphes. "
        "Si le plan est plus court, complète selon la structure cible."
    )

    kern_extra_de = (
        "- Genau ein Satz; keine Erw./Unterpunkte.\n" if target_paras <= 1 else ""
    )
    kern_extra_fr = (
        "- Exactement une phrase; pas de consid./sous-points.\n" if target_paras <= 1 else ""
    )

    de_user = f"""Schreibe die Suva-Zusammenfassung auf Deutsch (Text DE).

{common_rules}

{style_de}
{gold_orient_de}
Fachbegriffe (DE):
{glossar_block(config, 'de')}

Originalurteil (ggf. gekürzt):
{source}

Anforderungen:
- Genau {target_paras} Absätze, getrennt durch eine Leerzeile.
- {para_note_de}
{kern_extra_de}- Tragende Beträge/Grade behalten, wenn für das Thema nötig.
- Keine BGE/ATF-Urteilsnummern.
- Keine Meta-Kommentare, kein JSON, keine Überschriften, keine Labels.
"""
    fr_user = f"""Rédige le résumé Suva en français (Text FR).

{common_rules}

{style_fr}
{gold_orient_fr}
Terminologie (FR):
{glossar_block(config, 'fr')}

Arrêt original (éventuellement abrégé):
{source}

Exigences:
- Exactement {target_paras} paragraphes, séparés par une ligne vide.
- {para_note_fr}
{kern_extra_fr}- Tout le texte en français.
- Reprendre montants/degrés s'ils portent le thème.
- Pas de citations BGE/ATF.
- Pas de méta-commentaire, pas de JSON, pas de titres, pas d'étiquettes.
- Tu ne reçois pas de résumé allemand: pars du plan, de l'ancre thématique et de l'original.
"""

    if target_paras <= 1:
        sys_de = (
            "Du schreibst eine einzige Suva-Leitaussage auf Deutsch (ein Satz). "
            "Antworte nur mit diesem Satz."
        )
        sys_fr = (
            "Tu rédiges un seul énoncé Suva en français (une phrase). "
            "Réponds uniquement par cette phrase."
        )
        gen_tokens = 400
    else:
        sys_de = (
            f"Du schreibst Suva-Zusammenfassungen auf Deutsch mit genau {target_paras} Absätzen. "
            "Antworte nur mit dem Summary-Text."
        )
        sys_fr = (
            f"Tu rédiges des résumés Suva en français avec exactement {target_paras} paragraphes. "
            "Réponds uniquement par le texte du résumé."
        )
        gen_tokens = min(900 + target_paras * 450, 4500)

    def _para_count(t: str) -> int:
        return len([p for p in t.split("\n\n") if p.strip()])

    def _gen_de(extra: str = "") -> str:
        return chat_completion(
            [
                {"role": "system", "content": sys_de},
                {"role": "user", "content": de_user + extra},
            ],
            temperature=0.2,
            max_tokens=gen_tokens,
        )

    def _gen_fr(extra: str = "") -> str:
        return chat_completion(
            [
                {"role": "system", "content": sys_fr},
                {"role": "user", "content": fr_user + extra},
            ],
            temperature=0.2,
            max_tokens=gen_tokens,
        )

    # Parallel: roughly halves generate wall time
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_de = pool.submit(_gen_de)
        fut_fr = pool.submit(_gen_fr)
        text_de = fut_de.result()
        text_fr = fut_fr.result()

    de_n, fr_n = _para_count(text_de), _para_count(text_fr)
    # One repair pass if paragraph count is off (common failure mode on Train-45)
    repair_jobs = {}
    if de_n != target_paras and target_paras > 1:
        repair_jobs["de"] = (
            f"\n\nKORREKTUR: Dein Entwurf hatte {de_n} Absätze. "
            f"Schreibe den Text neu mit GENAU {target_paras} Absätzen "
            "(Leerzeile zwischen Absätzen). Behalte das Thema."
        )
    if fr_n != target_paras and target_paras > 1:
        repair_jobs["fr"] = (
            f"\n\nCORRECTION: Ton texte avait {fr_n} paragraphes. "
            f"Réécris avec EXACTEMENT {target_paras} paragraphes "
            "(ligne vide entre eux). Garde le même thème."
        )
    if repair_jobs:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = {}
            if "de" in repair_jobs:
                futs["de"] = pool.submit(_gen_de, repair_jobs["de"])
            if "fr" in repair_jobs:
                futs["fr"] = pool.submit(_gen_fr, repair_jobs["fr"])
            if "de" in futs:
                text_de = futs["de"].result()
            if "fr" in futs:
                text_fr = futs["fr"].result()
        de_n, fr_n = _para_count(text_de), _para_count(text_fr)

    theme_rewritten = False
    # Rewrite only when the draft misses the anchor but is already long enough
    # to carry the theme. One-liners stay as selected.
    if theme and target_paras >= 2 and not _anchor_covered(text_de, theme):
        extra_de = (
            f"\n\nKORREKTUR THEMA: Der Entwurf trifft den Themenanker nicht. "
            f"Schreibe neu so, dass diese Leitidee klar erkennbar ist: «{theme}». "
            f"Genau {target_paras} Absätze, Leerzeile dazwischen. Keine Nebenthemen."
        )
        extra_fr = (
            f"\n\nCORRECTION THÈME: Le brouillon ne couvre pas l'ancre. "
            f"Réécris pour que cette idée (en français) soit reconnaissable: «{theme}». "
            f"Exactement {target_paras} paragraphes, ligne vide entre eux."
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            new_de = pool.submit(_gen_de, extra_de).result()
            new_fr = pool.submit(_gen_fr, extra_fr).result()
        if _anchor_hit_count(new_de, theme) >= _anchor_hit_count(text_de, theme):
            text_de, text_fr = new_de, new_fr
            theme_rewritten = True
            de_n, fr_n = _para_count(text_de), _para_count(text_fr)

    pruef = []
    if truncated:
        pruef.append("Quelle wurde gekürzt — Abdeckung prüfen.")
    if abs(de_n - fr_n) > 0:
        pruef.append(f"Absatzzahl DE/FR unterschiedlich ({de_n} vs {fr_n}) — Vorschau ggf. erneut erzeugen.")
    if text_de and text_fr:
        ratio = len(text_fr) / max(len(text_de), 1)
        if ratio > 1.55 or ratio < 0.65:
            pruef.append(
                f"Länge DE/FR unausgewogen (FR/DE ≈ {ratio:.1f}) — Formulierungen sollten ähnlich dicht sein."
            )
    if not text_de.strip() or not text_fr.strip():
        pruef.append("Leerer Modell-Output — bitte erneut versuchen.")

    return {
        "beitragsform": beitragsform,
        "beitragsform_label": form.get("label", beitragsform),
        "case_id": parsed.case_id,
        "text_de": text_de.strip(),
        "text_fr": text_fr.strip(),
        "pruefhinweise": pruef,
        "source_truncated": truncated,
        "source_chars": len(source),
        "active_rules": prompts,
        "fr_prompt_excludes_de": True,
        "theme_rewritten": theme_rewritten,
    }


def form_meta(form_id: str | None = None) -> dict[str, Any]:
    config = load_config()
    fid = resolve_form_id(form_id)
    form = get_beitragsform(config, fid)
    return {
        "beitragsform": fid,
        "beitragsform_label": form.get("label", fid),
        "aufbau": form.get("aufbau", []),
        "gruppen": form.get("gruppen", []),
        "toggles": default_toggles(form),
    }
