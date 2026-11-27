"""Hybrid retriever over the local training index.

BM25 on the editorial profile, plus provision and question overlap.
Semantic weight stays 0 unless an embedding model is configured.
The current case and every validation id are excluded in code.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from .extractor import extract_provisions
from .reference_index import load_index, validation_ids
from .schemas import RetrievalHit

ROOT = Path(__file__).resolve().parents[1]


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-zäöüàâçéèêëïîôùû0-9]{3,}", (text or "").lower())


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self.docs = docs
        self.n = len(docs)
        self.df: dict[str, int] = defaultdict(int)
        self.avg = 0.0
        for doc in docs:
            self.avg += len(doc)
            for term in set(doc):
                self.df[term] += 1
        self.avg = (self.avg / self.n) if self.n else 0.0

    def score(self, query: list[str], index: int) -> float:
        if not self.n or self.avg <= 0:
            return 0.0
        doc = self.docs[index]
        tf = Counter(doc)
        dl = len(doc) or 1
        total = 0.0
        for term in query:
            if term not in tf:
                continue
            n_q = self.df.get(term, 0)
            idf = math.log(1 + (self.n - n_q + 0.5) / (n_q + 0.5))
            freq = tf[term]
            denom = freq + self.k1 * (1 - self.b + self.b * dl / self.avg)
            total += idf * (freq * (self.k1 + 1) / denom)
        return total


def _config() -> dict:
    path = ROOT / "config" / "suva_v9.json"
    return json.loads(path.read_text(encoding="utf-8")).get("retriever", {})


def _query_domains(export_id: str, docket: str, text: str) -> set[str]:
    blob = f"{export_id} {docket}\n{(text or '')[:800]}"
    found = set()
    if re.search(r"\b4A[_\s/]", blob):
        found.add("civil")
    if re.search(r"\b[89]C[_\s/]", blob):
        found.add("social_insurance")
    return found


def retrieve(
    *,
    original_text: str,
    export_id: str = "",
    source_sha256: str = "",
    docket: str = "",
    k: int | None = None,
    records: list[dict] | None = None,
) -> list[RetrievalHit]:
    cfg = _config()
    weights = cfg.get("weights") or {}
    k = k if k is not None else int(cfg.get("k") or 3)
    min_score = float(cfg.get("min_score") or 0.0)
    require_domain = bool(cfg.get("require_domain", True))
    query_domains = _query_domains(export_id, docket, original_text)
    blocked = validation_ids()
    pool = []
    for row in records if records is not None else load_index():
        rid = str(row.get("export_id") or "")
        if not rid or rid in blocked or row.get("split") == "validation":
            continue
        if export_id and rid == export_id:
            continue
        if source_sha256 and row.get("source_sha256") == source_sha256:
            continue
        if docket and row.get("docket") and row.get("docket") == docket:
            continue
        row_domains = set(row.get("legal_domains") or [])
        if require_domain and query_domains and row_domains and query_domains.isdisjoint(row_domains):
            continue
        pool.append(row)
    if not pool or k <= 0:
        return []

    docs = [_tokens(r.get("editorial_profile") or r.get("reference_de") or "") for r in pool]
    engine = BM25(docs)
    query = _tokens(original_text[:12000])
    q_prov = set(extract_provisions(original_text))
    q_quest = set(_tokens(original_text[:4000]))
    raw_bm: list[float] = [engine.score(query, i) for i in range(len(pool))]
    max_bm = max(raw_bm) or 1.0

    ranked: list[tuple[float, RetrievalHit]] = []
    for i, row in enumerate(pool):
        bm = raw_bm[i] / max_bm
        prov = _jaccard(q_prov, set(row.get("legal_provisions") or []))
        questions = " ".join(row.get("legal_questions") or [])
        qscore = _jaccard(q_quest, set(_tokens(questions + " " + (row.get("reference_de") or "")[:800])))
        row_domains = set(row.get("legal_domains") or [])
        domain = 1.0 if query_domains and row_domains and query_domains & row_domains else 0.0
        score = (
            float(weights.get("bm25", 0.35)) * bm
            + float(weights.get("provisions", 0.25)) * prov
            + float(weights.get("questions", 0.15)) * qscore
            + float(weights.get("domain", 0.25)) * domain
            + float(weights.get("semantic", 0.0)) * 0.0
        )
        reasons = []
        if prov > 0:
            shared = sorted(q_prov & set(row.get("legal_provisions") or []))[:4]
            reasons.append("Normen: " + ", ".join(shared) if shared else "Normüberlappung")
        if bm >= 0.45:
            reasons.append("ähnliches redaktionelles Profil")
        if qscore >= 0.08:
            reasons.append("ähnliche Fragestellung")
        if not reasons:
            reasons.append("schwache lexikalische Nähe")
        rid = str(row.get("export_id") or "")
        hit = RetrievalHit(
            case_id=str(row.get("case_id") or rid),
            export_id=rid,
            score=round(score, 4),
            reasons=reasons,
            legal_provisions=list(row.get("legal_provisions") or [])[:12],
            selected_units=list(row.get("selected_units") or [])[:6],
            omitted_topics=list(row.get("omitted_topics") or [])[:6],
            reference_de=str(row.get("reference_de") or ""),
            reference_fr=str(row.get("reference_fr") or ""),
            components={"bm25": round(bm, 3), "provisions": round(prov, 3), "questions": round(qscore, 3), "domain": round(domain, 3)},
        )
        ranked.append((score, hit))
    ranked.sort(key=lambda x: -x[0])
    kept: list[RetrievalHit] = []
    seen: set[str] = set()
    for score, hit in ranked:
        if score < min_score or hit.export_id in seen:
            continue
        seen.add(hit.export_id)
        kept.append(hit)
        if len(kept) >= k:
            break
    return kept
