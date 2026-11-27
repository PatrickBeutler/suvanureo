#!/usr/bin/env python3
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
s = json.loads((ROOT / "outputs" / "all55_eval_v1" / "summary.json").read_text(encoding="utf-8"))
hold = {
    r["id"]
    for r in json.loads((ROOT / "data" / "holdout10_form_guess.json").read_text(encoding="utf-8"))
}
cases = [c for c in s["cases"] if not c.get("error")]
train = [c for c in cases if c["id"] not in hold]
hout = [c for c in cases if c["id"] in hold]


def agg(rows: list[dict], name: str) -> None:
    n = len(rows)
    if not n:
        print(name, "empty")
        return

    def mean(k: str) -> float:
        return sum(c[k] for c in rows) / n

    print(f"{name} n={n}")
    print(
        f"  theme_hit={sum(c['theme_hit'] for c in rows)/n:.1%}  "
        f"para_ok={sum(c['para_ok'] for c in rows)/n:.1%}"
    )
    print(
        f"  DE f1={mean('de_token_f1'):.3f} ov={mean('de_overlap'):.3f}  "
        f"FR f1={mean('fr_token_f1'):.3f} ov={mean('fr_overlap'):.3f}"
    )
    print(f"  avg_s={mean('seconds'):.1f}")
    worst = sorted(rows, key=lambda c: c["de_token_f1"])[:5]
    print(
        "  worst DE:",
        ", ".join(
            f"{c['id'].replace('Export_', '')}={c['de_token_f1']:.2f}" for c in worst
        ),
    )
    best = sorted(rows, key=lambda c: -c["de_token_f1"])[:5]
    print(
        "  best DE:",
        ", ".join(
            f"{c['id'].replace('Export_', '')}={c['de_token_f1']:.2f}" for c in best
        ),
    )


agg(cases, "ALL55")
agg(train, "TRAIN45")
agg(hout, "HOLDOUT10")
