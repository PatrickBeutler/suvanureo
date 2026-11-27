#!/usr/bin/env python3
"""Merge train45 + holdout10 into one 55-case index."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    t = json.loads((ROOT / "data" / "train45_form_guess.json").read_text(encoding="utf-8"))
    h = json.loads((ROOT / "data" / "holdout10_form_guess.json").read_text(encoding="utf-8"))
    seen: set[str] = set()
    rows: list[dict] = []
    for r in t + h:
        rid = r["id"]
        if rid in seen:
            continue
        seen.add(rid)
        rows.append(r)
    jdir = ROOT / "judgements"
    if not jdir.is_dir() and (ROOT.parent / "judgements").is_dir():
        jdir = ROOT.parent / "judgements"
    miss = [
        r["id"]
        for r in rows
        if not (jdir / f"{r['id']}_ORIGINAL.txt").is_file()
    ]
    out = ROOT / "data" / "all55_form_guess.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"train={len(t)} holdout={len(h)} unique={len(rows)} missing_originals={len(miss)}")
    if miss:
        print("missing:", ", ".join(miss[:10]))
    print("wrote", out)
    return 0 if not miss else 1


if __name__ == "__main__":
    raise SystemExit(main())
