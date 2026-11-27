"""Run V9 on all train+validation cases. Does not overwrite V8 baselines.

Metrics focus on selection F1 (lexical alignment), token-F1, theme-hit, empty drafts.
Resume-friendly: existing case folders with meta.json are skipped unless --force.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config_loader import judgements_dir  # noqa: E402
from src.extractor import detect_language, segment_judgment  # noqa: E402
from src.html_parse import _section_paras  # noqa: E402
from src.pipeline_v9 import generate  # noqa: E402
from src.reference_index import _jaccard, _tokens, validation_ids  # noqa: E402

OUT = ROOT / "outputs" / "v9_all55_eval_v1"
JUDGEMENTS = judgements_dir()


def _tok(text: str) -> list[str]:
    return re.findall(r"[a-zäöüàâçéèêëïîôùû0-9]{3,}", (text or "").lower())


def token_f1(pred: str, gold: str) -> float:
    a, b = Counter(_tok(pred)), Counter(_tok(gold))
    if not a or not b:
        return 0.0
    overlap = sum((a & b).values())
    prec = overlap / sum(a.values())
    rec = overlap / sum(b.values())
    return 0.0 if prec + rec == 0 else 2 * prec * rec / (prec + rec)


def theme_hit(pred: str, gold: str) -> bool:
    g = _tok(gold)
    if not g:
        return False
    seeds = g[:6]
    p = set(_tok(pred))
    return sum(1 for t in seeds if t in p) >= max(1, len(seeds) // 2)


def gold_segments(export_id: str, original: str) -> set[str]:
    html_path = JUDGEMENTS / f"{export_id}.html"
    if not html_path.is_file():
        return set()
    html = html_path.read_text(encoding="utf-8")
    section = "Text FR" if detect_language(original) == "fr" else "Text DE"
    segments = segment_judgment(original)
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


def case_list() -> list[dict]:
    train = json.loads((ROOT / "data" / "train_cases.json").read_text(encoding="utf-8"))
    val = json.loads((ROOT / "data" / "validation_cases.json").read_text(encoding="utf-8"))
    rows = [{**r, "split": r.get("split") or "train"} for r in train]
    rows += [{**r, "split": "validation"} for r in val]
    return rows


def run_one(export_id: str, split: str) -> dict:
    original = (JUDGEMENTS / f"{export_id}_ORIGINAL.txt").read_text(encoding="utf-8")
    html = (JUDGEMENTS / f"{export_id}.html").read_text(encoding="utf-8")
    gold_de = "\n\n".join(_section_paras(html, "Text DE"))
    gold_fr = "\n\n".join(_section_paras(html, "Text FR"))
    started = time.time()
    result = generate(
        original_text=original,
        filename=f"{export_id}_ORIGINAL.txt",
        languages=["de", "fr"],
        include_semantic=False,
    )
    selected_segs = set()
    for s in result["manifest"].get("selected_units") or []:
        refs = s.get("source_refs") or []
        if refs:
            selected_segs.add(refs[0].get("segment_id") or "")
    selected_segs.discard("")
    gold = gold_segments(export_id, original)
    tp = len(selected_segs & gold)
    precision = tp / len(selected_segs) if selected_segs else 0.0
    recall = tp / len(gold) if gold else 0.0
    sel_f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    text_de = result.get("text_de") or ""
    text_fr = result.get("text_fr") or ""
    majors = [f for f in (result.get("findings") or []) if f.get("severity") == "major"]
    meta = {
        "id": export_id,
        "split": split,
        "status": result.get("status"),
        "seconds": round(time.time() - started, 2),
        "llm_calls": result.get("llm_calls"),
        "auto_corrected": result.get("auto_corrected") or [],
        "n_retrieval": len(result.get("retrieval") or []),
        "retrieval_ids": [h.get("export_id") for h in (result.get("retrieval") or [])],
        "self_retrieved": export_id in {h.get("export_id") for h in (result.get("retrieval") or [])},
        "n_selected": len(selected_segs),
        "selection_precision": round(precision, 3),
        "selection_recall": round(recall, 3),
        "selection_f1": round(sel_f1, 3),
        "de_token_f1": round(token_f1(text_de, gold_de), 3),
        "fr_token_f1": round(token_f1(text_fr, gold_fr), 3),
        "theme_hit": theme_hit(text_de, gold_de) if gold_de else theme_hit(text_fr, gold_fr),
        "de_chars": len(text_de),
        "fr_chars": len(text_fr),
        "de_empty": len(text_de.strip()) < 80,
        "fr_empty": len(text_fr.strip()) < 80,
        "major_findings": len(majors),
        "finding_codes": sorted({f.get("error_code") for f in majors}),
        "n_de_paras": len([p for p in re.split(r"\n\s*\n", text_de.strip()) if p.strip()]),
        "n_fr_paras": len([p for p in re.split(r"\n\s*\n", text_fr.strip()) if p.strip()]),
        "n_de_gold": len([p for p in re.split(r"\n\s*\n", gold_de.strip()) if p.strip()]),
        "n_fr_gold": len([p for p in re.split(r"\n\s*\n", gold_fr.strip()) if p.strip()]),
    }
    folder = OUT / export_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "RESULT_DE.txt").write_text(text_de, encoding="utf-8")
    (folder / "RESULT_FR.txt").write_text(text_fr, encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "manifest.json").write_text(
        json.dumps(result.get("manifest") or {}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return meta


def summarize(rows: list[dict]) -> dict:
    def avg(key: str, subset: list[dict] | None = None) -> float:
        data = subset if subset is not None else rows
        vals = [r[key] for r in data if key in r]
        return round(sum(vals) / len(vals), 3) if vals else 0.0

    train = [r for r in rows if r.get("split") == "train"]
    val = [r for r in rows if r.get("split") == "validation"]
    return {
        "n": len(rows),
        "errors": sum(1 for r in rows if r.get("error")),
        "theme_acc": avg("theme_hit"),
        "avg_selection_f1": avg("selection_f1"),
        "avg_de_f1": avg("de_token_f1"),
        "avg_fr_f1": avg("fr_token_f1"),
        "de_empty_rate": avg("de_empty"),
        "fr_empty_rate": avg("fr_empty"),
        "self_retrieved": sum(1 for r in rows if r.get("self_retrieved")),
        "avg_seconds": avg("seconds"),
        "train": {
            "n": len(train),
            "theme_acc": avg("theme_hit", train),
            "avg_selection_f1": avg("selection_f1", train),
            "avg_de_f1": avg("de_token_f1", train),
            "avg_fr_f1": avg("fr_token_f1", train),
        },
        "validation": {
            "n": len(val),
            "theme_acc": avg("theme_hit", val),
            "avg_selection_f1": avg("selection_f1", val),
            "avg_de_f1": avg("de_token_f1", val),
            "avg_fr_f1": avg("fr_token_f1", val),
        },
        "worst_de": sorted(rows, key=lambda r: r.get("de_token_f1", 0))[:8],
        "best_de": sorted(rows, key=lambda r: -r.get("de_token_f1", 0))[:8],
        "cases": rows,
    }


def write_summary(summary: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# V9 All-55 Eval",
        "",
        f"n={summary['n']} · errors={summary['errors']} · theme={summary['theme_acc']} · "
        f"selF1={summary['avg_selection_f1']} · DE F1={summary['avg_de_f1']} · FR F1={summary['avg_fr_f1']}",
        f"empty DE={summary['de_empty_rate']} · empty FR={summary['fr_empty_rate']} · "
        f"Ø {summary['avg_seconds']}s · self_retrieved={summary['self_retrieved']}",
        "",
        "## Train / Validation",
        "",
        f"- Train {summary['train']}",
        f"- Validation {summary['validation']}",
        "",
        "## Worst DE F1",
        "",
    ]
    for r in summary["worst_de"]:
        lines.append(
            f"- `{r['id']}` DE={r.get('de_token_f1')} FR={r.get('fr_token_f1')} "
            f"sel={r.get('selection_f1')} theme={r.get('theme_hit')}"
        )
    (OUT / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    force = "--force" in sys.argv
    only_val = "--validation" in sys.argv
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    rows_done = []
    cases = case_list()
    if only_val:
        cases = [c for c in cases if c.get("split") == "validation"]
        force = True
    if limit:
        cases = cases[:limit]
    print(f"cases={len(cases)} out={OUT} validation_excluded_from_index={len(validation_ids())}")
    for i, row in enumerate(cases, 1):
        export_id = row["id"]
        meta_path = OUT / export_id / "meta.json"
        if meta_path.is_file() and not force:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            rows_done.append(meta)
            print(f"[{i}/{len(cases)}] skip {export_id}")
            continue
        print(f"[{i}/{len(cases)}] run {export_id} …", flush=True)
        try:
            meta = run_one(export_id, row.get("split") or "train")
            print(
                f"  DE={meta['de_token_f1']} FR={meta['fr_token_f1']} sel={meta['selection_f1']} "
                f"theme={meta['theme_hit']} {meta['seconds']}s calls={meta['llm_calls']}",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001
            meta = {
                "id": export_id,
                "split": row.get("split") or "train",
                "error": str(exc),
                "theme_hit": False,
                "selection_f1": 0.0,
                "de_token_f1": 0.0,
                "fr_token_f1": 0.0,
                "de_empty": True,
                "fr_empty": True,
                "seconds": 0.0,
                "self_retrieved": False,
            }
            folder = OUT / export_id
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"  ERROR {exc}", flush=True)
        rows_done.append(meta)
        # Always refresh summary from all finished metas on disk (supports --validation re-runs).
        disk_rows = []
        for meta_file in sorted(OUT.glob("*/meta.json")):
            disk_rows.append(json.loads(meta_file.read_text(encoding="utf-8")))
        write_summary(summarize(disk_rows or rows_done))
    disk_rows = []
    for meta_file in sorted(OUT.glob("*/meta.json")):
        disk_rows.append(json.loads(meta_file.read_text(encoding="utf-8")))
    summary = summarize(disk_rows or rows_done)
    write_summary(summary)
    print(json.dumps({k: summary[k] for k in summary if k != "cases"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
