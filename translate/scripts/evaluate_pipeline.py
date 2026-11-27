"""Local V9 checks. Does not call a model and does not overwrite historical evals.

Selection precision/recall below uses the deterministic selector fallback
against lexical alignments of the 10 validation cases. It is not a live
quality score of the writers.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config_loader import judgements_dir  # noqa: E402
from src.extractor import extract_case  # noqa: E402
from src.html_parse import _section_paras  # noqa: E402
from src.pipeline_v9 import prepare  # noqa: E402
from src.reference_index import validation_ids  # noqa: E402
from src.schemas import Unit  # noqa: E402

JUDGEMENTS = judgements_dir()


def _gold_segments(export_id: str) -> set[str]:
    from src.extractor import detect_language, segment_judgment
    from src.reference_index import _jaccard, _tokens

    original = (JUDGEMENTS / f"{export_id}_ORIGINAL.txt").read_text(encoding="utf-8")
    html = (JUDGEMENTS / f"{export_id}.html").read_text(encoding="utf-8")
    segments = segment_judgment(original)
    section = "Text FR" if detect_language(original) == "fr" else "Text DE"
    wanted = set()
    for para in _section_paras(html, section):
        pt = _tokens(para)
        best = None
        best_score = 0.0
        for seg in segments:
            if seg.kind == "rubrum":
                continue
            score = _jaccard(pt, _tokens(seg.text))
            if score > best_score:
                best_score = score
                best = seg
        if best and best_score >= 0.12:
            wanted.add(best.segment_id)
    return wanted


def main() -> None:
    out_dir = ROOT / "outputs" / "v9_eval_local"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for export_id in sorted(validation_ids()):
        original = (JUDGEMENTS / f"{export_id}_ORIGINAL.txt").read_text(encoding="utf-8")
        prepared = prepare(original_text=original, filename=f"{export_id}_ORIGINAL.txt", chat=None)
        units = [Unit(**u) for u in prepared["units"]]
        by_id = {u.unit_id: u for u in units}
        chosen = {
            by_id[s["unit_id"]].source_refs[0].segment_id
            for s in prepared["manifest"]["selected_units"]
            if s["unit_id"] in by_id and by_id[s["unit_id"]].source_refs
        }
        gold = _gold_segments(export_id)
        tp = len(chosen & gold)
        precision = tp / len(chosen) if chosen else 0.0
        recall = tp / len(gold) if gold else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
        rows.append(
            {
                "export_id": export_id,
                "mode": "deterministic_fallback",
                "precision": round(precision, 3),
                "recall": round(recall, 3),
                "f1": round(f1, 3),
                "selected_segments": sorted(chosen),
                "aligned_segments": sorted(gold),
                "retrieval": [h["export_id"] for h in prepared["retrieval"]],
                "self_retrieved": export_id in {h["export_id"] for h in prepared["retrieval"]},
            }
        )
        print(export_id, f"P {precision:.2f} R {recall:.2f} F1 {f1:.2f} refs {rows[-1]['retrieval']}")
    summary = {
        "note": "Kein Live-Modell. Fallback-Selektion gegen lexikalische Ausrichtung der Validierungsfälle in der Originalsprache. Kein Token-F1.",
        "n": len(rows),
        "mean_f1": round(sum(r["f1"] for r in rows) / len(rows), 3) if rows else 0,
        "cases": rows,
    }
    (out_dir / "selection_fallback.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("wrote", out_dir / "selection_fallback.json")


if __name__ == "__main__":
    main()
