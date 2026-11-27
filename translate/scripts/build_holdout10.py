#!/usr/bin/env python3
"""Build holdout10 index (cases 46–55) from judgements not in train45."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(ROOT))


def guess_form(n: int, de0: str) -> str:
    if n <= 1:
        return "kernaussage"
    if n >= 3 or de0.startswith(("Versicherte", "Versicherter", "Assuré", "Assurée")):
        return "fallnotiz"
    # 2 paras: often regel or kern
    if re.search(r"\b(Art\.|muss|ist .+ verpflichtet|Übergangsfrist)\b", de0):
        return "regel_mit_fallbezug"
    return "fallnotiz"


def main() -> None:
    train = {
        r["id"]
        for r in json.loads((ROOT / "data" / "train45_form_guess.json").read_text(encoding="utf-8"))
    }
    from src.html_parse import _section_paras

    rows = []
    for orig in sorted((ROOT / "judgements").glob("*_ORIGINAL.txt")):
        export_id = re.sub(r"_ORIGINAL$", "", orig.stem)
        if export_id in train:
            continue
        html = ROOT / "judgements" / f"{export_id}.html"
        if not html.is_file():
            print("skip missing html", export_id)
            continue
        raw = html.read_text(encoding="utf-8")
        de = _section_paras(raw, "Text DE")
        fr = _section_paras(raw, "Text FR")
        de0 = (de[0][:140] if de else "")
        form = guess_form(len(de), de0)
        rows.append(
            {
                "id": export_id,
                "form": form,
                "n_de": len(de),
                "n_fr": len(fr),
                "author": "",
                "de0": de0,
                "split": "holdout",
            }
        )
    out = ROOT / "data" / "holdout10_form_guess.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(rows)} holdout cases → {out}")
    for r in rows:
        print(f"  {r['id']}: {r['form']} paras={r['n_de']}/{r['n_fr']}")


if __name__ == "__main__":
    main()
