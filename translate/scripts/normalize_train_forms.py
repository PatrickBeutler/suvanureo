#!/usr/bin/env python3
"""Normalize mixed_or_unclear forms and sync config examples."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def normalize_form(row: dict) -> str:
    form = str(row.get("form") or "")
    n = int(row.get("n_de") or row.get("n_fr") or 1)
    de0 = str(row.get("de0") or "")
    # Long multi-paragraph "kernaussage" labels are Fallnotizen in practice
    if form == "kernaussage" and n >= 3:
        return "fallnotiz"
    if form in {"kernaussage", "fallnotiz", "regel_mit_fallbezug"}:
        return form
    if n <= 1:
        return "kernaussage"
    if de0.startswith(("Versicherte", "Versicherter", "Assuré", "Assurée")) or n >= 3:
        return "fallnotiz"
    return "kernaussage"


def main() -> None:
    path = ROOT / "data" / "train45_form_guess.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    print("before", Counter(r["form"] for r in rows))
    for row in rows:
        old = row["form"]
        new = normalize_form(row)
        if old != new:
            row["form_was"] = old
            row["form"] = new
    print("after", Counter(r["form"] for r in rows))
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    cfg_path = ROOT / "config" / "suva_zusammenfassung.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    by: dict[str, list[str]] = {
        "kernaussage": [],
        "fallnotiz": [],
        "regel_mit_fallbezug": [],
    }
    for row in rows:
        by.setdefault(row["form"], []).append(row["id"])
    for rule in cfg["beitragsform_auswahl"]["regeln"]:
        form = rule["dann"]
        if form not in by:
            continue
        old = rule.get("beispiele") or []
        merged: list[str] = []
        for x in list(old) + by[form]:
            if x not in merged:
                merged.append(x)
        rule["beispiele"] = merged[:15]
    # store full train map for tooling
    cfg["train45_forms"] = {row["id"]: row["form"] for row in rows}
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("config synced")
    for k, v in by.items():
        print(k, len(v))


if __name__ == "__main__":
    main()
