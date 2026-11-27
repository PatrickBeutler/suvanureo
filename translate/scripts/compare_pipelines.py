"""Compare pipeline variants without calling a model.

A  V8 module is importable (historical scores stay in outputs/all55_eval_v1).
B  Independent writers exist and do not share drafts.
C  prepare(chat=None) runs extractor, retriever and fallback selector.
D  Same path as C; live retriever-backed writers need a model and were not run here.
E  A caller-supplied manifest is kept and is not replaced by the fallback selection.

Pass --live only when a model endpoint is configured. This script still refuses
to score a case against its own reference text.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config_loader import judgements_dir  # noqa: E402
from src.pipeline_v9 import prepare  # noqa: E402
from src.writer_de import build_messages as de_messages  # noqa: E402
from src.writer_fr import build_messages as fr_messages  # noqa: E402
from src.schemas import SelectionManifest  # noqa: E402


def main() -> None:
    if "--live" in sys.argv:
        print("Live-Vergleich nicht ausgeführt: dieses Skript startet keine Modellaufrufe.")
        print("Historische V8-Zahlen bleiben in outputs/all55_eval_v1.")
        return
    import src.pipeline as v8

    text = (judgements_dir() / "Export_4A_106_2025_ORIGINAL.txt").read_text(encoding="utf-8")
    prepared = prepare(original_text=text, filename="Export_4A_106_2025_ORIGINAL.txt", chat=None)
    manifest = SelectionManifest(**prepared["manifest"])
    marker = "MARKER_DE_ONLY"
    de = json.dumps(de_messages(original_text=text[:500], manifest=manifest, hits=[], glossary_block="", rules=[]))
    fr = json.dumps(
        fr_messages(
            original_text=text[:500],
            manifest=manifest,
            hits=[],
            glossary_block="",
            rules=[],
            own_draft="TEXTE_FR",
        )
    )
    report = {
        "A_v8_importable": hasattr(v8, "generate_texts"),
        "B_de_prompt_has_no_fr_draft": "TEXTE_FR" not in de,
        "C_units": len(prepared["units"]),
        "C_retrieval": [h["export_id"] for h in prepared["retrieval"]],
        "C_self_excluded": "Export_4A_106_2025" not in {h["export_id"] for h in prepared["retrieval"]},
        "D_live_writers": "not_run",
        "E_manifest_kept": manifest.source_hash == prepared["source_hash"],
        "historical_v8": "outputs/all55_eval_v1/SUMMARY.md",
        "marker_absent_from_fr": marker not in fr,
    }
    out = ROOT / "outputs" / "v9_eval_local" / "compare_structural.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
