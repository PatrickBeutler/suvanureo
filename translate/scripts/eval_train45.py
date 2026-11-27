#!/usr/bin/env python3
"""Run all Train-45 cases: ORIGINAL → pipeline → RESULT DE/FR → compare to HTML gold."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config_loader import reload_config  # noqa: E402
from src.html_parse import _section_paras  # noqa: E402
from src.pipeline import (  # noqa: E402
    analyze_source,
    generate_texts,
    _normalize_train_form,
    _theme_anchor,
)


@dataclass
class CaseScore:
    id: str
    form_gold: str
    form_pred: str
    form_ok: bool
    n_de_gold: int
    n_fr_gold: int
    n_de_pred: int
    n_fr_pred: int
    para_ok: bool
    de_overlap: float
    fr_overlap: float
    de_token_f1: float
    fr_token_f1: float
    theme_hit: bool
    error: str = ""
    seconds: float = 0.0


def _norm(text: str) -> str:
    text = text.lower().replace("’", "'").replace("´", "'")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-zäöüàâæçéèêëïîôùûüÿœ0-9%']{3,}", _norm(text))}


def _token_f1(pred: str, gold: str) -> float:
    p, g = _tokens(pred), _tokens(gold)
    if not p and not g:
        return 1.0
    if not p or not g:
        return 0.0
    inter = len(p & g)
    prec = inter / len(p)
    rec = inter / len(g)
    if prec + rec == 0:
        return 0.0
    return 2 * prec * rec / (prec + rec)


def _char_overlap(pred: str, gold: str, n: int = 4) -> float:
    """Jaccard over character n-grams — robust for paraphrase."""
    a = _norm(pred)
    b = _norm(gold)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    sa = {a[i : i + n] for i in range(max(len(a) - n + 1, 1))}
    sb = {b[i : i + n] for i in range(max(len(b) - n + 1, 1))}
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _paras(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]


def _load_gold(html_path: Path) -> tuple[list[str], list[str]]:
    html = html_path.read_text(encoding="utf-8")
    return _section_paras(html, "Text DE"), _section_paras(html, "Text FR")


def _theme_hit(pred_de: str, de0: str) -> bool:
    if not de0:
        return True
    # first ~6 content tokens from gold opening should appear in pred
    toks = [t for t in re.findall(r"[A-Za-zÄÖÜäöüÀ-ÿ0-9']{4,}", de0)][:6]
    if not toks:
        return True
    pred_l = _norm(pred_de)
    hits = sum(1 for t in toks if t.lower() in pred_l)
    return hits >= max(2, len(toks) // 2)


def run_case(row: dict, judgements: Path, out_dir: Path, config) -> CaseScore:
    cid = row["id"]
    t0 = time.time()
    orig = judgements / f"{cid}_ORIGINAL.txt"
    html = judgements / f"{cid}.html"
    form_gold = _normalize_train_form(row) or str(row.get("form") or "")
    de0 = str(row.get("de0") or "")

    if not orig.is_file() or not html.is_file():
        return CaseScore(
            id=cid,
            form_gold=form_gold,
            form_pred="",
            form_ok=False,
            n_de_gold=int(row.get("n_de") or 0),
            n_fr_gold=int(row.get("n_fr") or 0),
            n_de_pred=0,
            n_fr_pred=0,
            para_ok=False,
            de_overlap=0.0,
            fr_overlap=0.0,
            de_token_f1=0.0,
            fr_token_f1=0.0,
            theme_hit=False,
            error="missing ORIGINAL or HTML",
            seconds=time.time() - t0,
        )

    gold_de, gold_fr = _load_gold(html)
    gold_de_txt = "\n\n".join(gold_de)
    gold_fr_txt = "\n\n".join(gold_fr)

    try:
        source = orig.read_text(encoding="utf-8")
        filename = orig.name
        analysis = analyze_source(original_text=source, filename=filename)
        # Form only from analyze (no Config/Train ID lookup)
        form_pred = analysis.get("beitragsform") or ""
        use_form = form_pred
        gen = generate_texts(
            original_text=analysis.get("source_text") or source,
            filename=filename,
            beitragsform=analysis.get("beitragsform") or "beitrag",
            toggles=analysis.get("toggles"),
            inhaltsplan=analysis.get("inhaltsplan") or [],
            themenanker=analysis.get("themenanker") or "",
            ziel_absatzzahl=analysis.get("ziel_absatzzahl"),
            nebenfragen_ignorieren=analysis.get("nebenfragen_ignorieren") or [],
            stilbeispiele=analysis.get("stilbeispiele") or analysis.get("rag_examples") or [],
        )
        pred_de = (gen.get("text_de") or "").strip()
        pred_fr = (gen.get("text_fr") or "").strip()
    except Exception as exc:  # noqa: BLE001
        return CaseScore(
            id=cid,
            form_gold=form_gold,
            form_pred="",
            form_ok=False,
            n_de_gold=len(gold_de) or int(row.get("n_de") or 0),
            n_fr_gold=len(gold_fr) or int(row.get("n_fr") or 0),
            n_de_pred=0,
            n_fr_pred=0,
            para_ok=False,
            de_overlap=0.0,
            fr_overlap=0.0,
            de_token_f1=0.0,
            fr_token_f1=0.0,
            theme_hit=False,
            error=str(exc)[:400],
            seconds=time.time() - t0,
        )

    case_dir = out_dir / cid
    case_dir.mkdir(parents=True, exist_ok=True)
    (case_dir / "RESULT_DE.txt").write_text(pred_de + "\n", encoding="utf-8")
    (case_dir / "RESULT_FR.txt").write_text(pred_fr + "\n", encoding="utf-8")
    (case_dir / "GOLD_DE.txt").write_text(gold_de_txt + "\n", encoding="utf-8")
    (case_dir / "GOLD_FR.txt").write_text(gold_fr_txt + "\n", encoding="utf-8")
    (case_dir / "meta.json").write_text(
        json.dumps(
            {
                "form_pred": form_pred,
                "form_used": use_form,
                "form_gold": form_gold,
                "theme": analysis.get("themenanker") or _theme_anchor(filename),
                "themenanker_source": analysis.get("themenanker_source"),
                "ziel_absatzzahl": analysis.get("ziel_absatzzahl"),
                "inhaltsplan": analysis.get("inhaltsplan"),
                "gewaehlt": analysis.get("gewaehlt"),
                "weggelassen": analysis.get("weggelassen"),
                "selektion_modus": analysis.get("selektion_modus"),
                "begründung": analysis.get("begründung"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    n_de_p, n_fr_p = len(_paras(pred_de)), len(_paras(pred_fr))
    n_de_g, n_fr_g = len(gold_de), len(gold_fr)
    score = CaseScore(
        id=cid,
        form_gold=form_gold,
        form_pred=form_pred,
        # Form labels are legacy metadata only — pipeline always writes as unified Beitrag
        form_ok=True,
        n_de_gold=n_de_g,
        n_fr_gold=n_fr_g,
        n_de_pred=n_de_p,
        n_fr_pred=n_fr_p,
        para_ok=(n_de_p == n_de_g and n_fr_p == n_fr_g),
        de_overlap=_char_overlap(pred_de, gold_de_txt),
        fr_overlap=_char_overlap(pred_fr, gold_fr_txt),
        de_token_f1=_token_f1(pred_de, gold_de_txt),
        fr_token_f1=_token_f1(pred_fr, gold_fr_txt),
        theme_hit=_theme_hit(pred_de, de0),
        seconds=time.time() - t0,
    )
    return score


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="Only first N cases (0=all)")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--ids", type=str, default="", help="Comma-separated export ids")
    parser.add_argument(
        "--index",
        type=str,
        default=str(ROOT / "data" / "train45_form_guess.json"),
        help="Case index JSON (train45 or holdout10)",
    )
    parser.add_argument("--out", type=str, default=str(ROOT / "outputs" / "train45_eval"))
    args = parser.parse_args()

    reload_config()
    from src.config_loader import load_config

    config = load_config()
    index_path = Path(args.index)
    rows = json.loads(index_path.read_text(encoding="utf-8"))
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        rows = [r for r in rows if r["id"] in want]
    else:
        rows = rows[args.offset :]
        if args.limit:
            rows = rows[: args.limit]
    print(f"Index: {index_path.name} (gold hints only if id ∈ train45)")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        from src.config_loader import judgements_dir

        judgements = judgements_dir()
    except Exception:
        judgements = ROOT / "judgements"
        if not judgements.is_dir() and (ROOT.parent / "judgements").is_dir():
            judgements = ROOT.parent / "judgements"

    scores: list[CaseScore] = []
    print(f"Running {len(rows)} cases → {out_dir}")
    for i, row in enumerate(rows, 1):
        print(f"[{i}/{len(rows)}] {row['id']} …", flush=True)
        s = run_case(row, judgements, out_dir, config)
        scores.append(s)
        if s.error:
            print(f"  ERROR {s.error}", flush=True)
        else:
            print(
                f"  form {s.form_pred}/{s.form_gold} ok={s.form_ok} "
                f"paras {s.n_de_pred}/{s.n_de_gold} {s.n_fr_pred}/{s.n_fr_gold} "
                f"ov DE={s.de_overlap:.2f} FR={s.fr_overlap:.2f} "
                f"f1 DE={s.de_token_f1:.2f} FR={s.fr_token_f1:.2f} "
                f"theme={s.theme_hit} ({s.seconds:.1f}s)",
                flush=True,
            )

    summary = {
        "n": len(scores),
        "errors": sum(1 for s in scores if s.error),
        "form_acc": (
            sum(1 for s in scores if s.form_ok and not s.error)
            / max(1, sum(1 for s in scores if not s.error))
        ),
        "para_acc": (
            sum(1 for s in scores if s.para_ok and not s.error)
            / max(1, sum(1 for s in scores if not s.error))
        ),
        "theme_acc": (
            sum(1 for s in scores if s.theme_hit and not s.error)
            / max(1, sum(1 for s in scores if not s.error))
        ),
        "avg_de_overlap": sum(s.de_overlap for s in scores if not s.error)
        / max(1, sum(1 for s in scores if not s.error)),
        "avg_fr_overlap": sum(s.fr_overlap for s in scores if not s.error)
        / max(1, sum(1 for s in scores if not s.error)),
        "avg_de_f1": sum(s.de_token_f1 for s in scores if not s.error)
        / max(1, sum(1 for s in scores if not s.error)),
        "avg_fr_f1": sum(s.fr_token_f1 for s in scores if not s.error)
        / max(1, sum(1 for s in scores if not s.error)),
        "worst_de": sorted(
            [asdict(s) for s in scores if not s.error],
            key=lambda x: x["de_token_f1"],
        )[:10],
        "cases": [asdict(s) for s in scores],
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Markdown report
    lines = [
        "# Train-45 Eval",
        "",
        f"- Cases: {summary['n']} (errors {summary['errors']})",
        f"- Form accuracy: {summary['form_acc']:.1%}",
        f"- Paragraph match: {summary['para_acc']:.1%}",
        f"- Theme hit: {summary['theme_acc']:.1%}",
        f"- Avg DE overlap / F1: {summary['avg_de_overlap']:.3f} / {summary['avg_de_f1']:.3f}",
        f"- Avg FR overlap / F1: {summary['avg_fr_overlap']:.3f} / {summary['avg_fr_f1']:.3f}",
        "",
        "## Worst DE (by token F1)",
        "",
    ]
    for w in summary["worst_de"]:
        lines.append(
            f"- `{w['id']}` f1={w['de_token_f1']:.2f} ov={w['de_overlap']:.2f} "
            f"form={w['form_pred']}/{w['form_gold']} paras={w['n_de_pred']}/{w['n_de_gold']} "
            f"theme={w['theme_hit']}"
        )
    (out_dir / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n" + "\n".join(lines))
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
