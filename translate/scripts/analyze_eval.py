#!/usr/bin/env python3
import json
from pathlib import Path

s = json.loads(Path("outputs/train45_eval/summary.json").read_text(encoding="utf-8"))
bad = [c for c in s["cases"] if not c["para_ok"] and not c["error"]]
print("para mismatches", len(bad))
for c in sorted(bad, key=lambda x: abs(x["n_de_pred"] - x["n_de_gold"]), reverse=True):
    print(
        c["id"],
        "DE",
        c["n_de_pred"],
        "/",
        c["n_de_gold"],
        "FR",
        c["n_fr_pred"],
        "/",
        c["n_fr_gold"],
        c["form_gold"],
    )
tm = [c for c in s["cases"] if not c["theme_hit"] and not c["error"]]
print("theme misses", len(tm))
for c in tm:
    print("-", c["id"], c["form_gold"], "f1", round(c["de_token_f1"], 2))
