"""The retrieval pipeline, with every stage recorded.

    scope -> visible set -> BM25 + dense -> RRF -> dedupe -> rerank -> budget

Each stage's output is kept on the result, so the evidence panel can show a
reviewer not just what was retrieved but why it rose: where BM25 put it,
where the vector half put it if it ran, what fusion made of the two and what
the reranker did. Retrieval that cannot explain itself is not auditable, and
this corpus is one where somebody will ask.

The one rule worth repeating: the visible set is computed before anything is
scored. Filtering afterwards would let a chunk the reader may not see change
the ranking of the chunks they can.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from backend.services.rag.config import RagConfig, load_config
from backend.services.rag.embeddings.provider import cosine, get_provider
from backend.services.rag.indexing.index_manager import CaseIndex
from backend.services.rag.retrieval import fusion
from backend.services.rag.retrieval.fusion import Scored
from backend.services.rag.retrieval.query_classifier import QueryPlan
from backend.services.rag.retrieval.reranker import EvidenceReranker, Reranker
from backend.services.rag.security.access_control import (Scope, visible,
                                                          withheld_summary)


@dataclass
class RetrievalResult:
    plan: QueryPlan
    selected: list[Scored] = field(default_factory=list)
    considered: list[Scored] = field(default_factory=list)
    stages: dict = field(default_factory=dict)
    timings_ms: dict = field(default_factory=dict)
    withheld: dict = field(default_factory=dict)
    dense_state: str = "not run"
    context_words: int = 0

    @property
    def found_nothing(self) -> bool:
        return not self.selected

    def to_dict(self) -> dict:
        return {
            "plan": self.plan.to_dict(),
            "selected": [s.to_dict() for s in self.selected],
            "considered": len(self.considered),
            "stages": self.stages,
            "timings_ms": self.timings_ms,
            "withheld": self.withheld,
            "dense": self.dense_state,
            "context_words": self.context_words,
        }


def retrieve(index: CaseIndex, plan: QueryPlan, scope: Scope,
             cfg: RagConfig | None = None,
             reranker: Reranker | None = None) -> RetrievalResult:
    cfg = cfg or load_config()
    reranker = reranker or EvidenceReranker()
    result = RetrievalResult(plan=plan, dense_state=index.dense_state)
    timings: dict[str, float] = {}

    t0 = time.perf_counter()
    allowed = visible(index.chunks, scope)
    result.withheld = withheld_summary(index.chunks, scope)
    timings["filter"] = (time.perf_counter() - t0) * 1000
    result.stages["visible_chunks"] = len(allowed)
    if not allowed:
        result.timings_ms = {k: round(v, 2) for k, v in timings.items()}
        return result

    # The query the retrievers see. Expansions are additive: the original
    # words are always present, so rewriting can add recall but cannot change
    # what was asked.
    query = plan.original
    if plan.expansions:
        query = query + " " + " ".join(e.split(" -> ")[1] for e in plan.expansions)

    rankings: dict[str, list[tuple[str, float]]] = {}

    t0 = time.perf_counter()
    rankings["bm25"] = index.lexical.search(
        query, cfg.retrieval.lexical_candidates, allowed=allowed)
    timings["bm25"] = (time.perf_counter() - t0) * 1000
    result.stages["bm25_candidates"] = len(rankings["bm25"])

    if index.dense_available:
        t0 = time.perf_counter()
        try:
            provider = get_provider()
            vector = provider.embed([query])[0]
            scored = [
                (chunk_id, cosine(vector, index.vectors[chunk_id]))
                for chunk_id in allowed if chunk_id in index.vectors
            ]
            scored.sort(key=lambda kv: -kv[1])
            rankings["dense"] = scored[:cfg.retrieval.vector_candidates]
            result.stages["dense_candidates"] = len(rankings["dense"])
        except Exception as exc:                        # noqa: BLE001
            result.dense_state = f"failed at query time: {type(exc).__name__}"
        timings["dense"] = (time.perf_counter() - t0) * 1000
    else:
        result.stages["dense_candidates"] = 0

    t0 = time.perf_counter()
    fused = fusion.reciprocal_rank_fusion(rankings, index.chunks,
                                          k=cfg.retrieval.rrf_k)
    timings["fusion"] = (time.perf_counter() - t0) * 1000
    result.stages["fused"] = len(fused)

    t0 = time.perf_counter()
    deduped = fusion.suppress_near_duplicates(
        fused, cfg.retrieval.near_duplicate_jaccard)
    timings["dedupe"] = (time.perf_counter() - t0) * 1000
    result.stages["after_dedupe"] = len(deduped)

    candidates = deduped[:cfg.retrieval.rerank_candidates]

    t0 = time.perf_counter()
    ranked = reranker.rerank(plan, list(candidates))
    timings["rerank"] = (time.perf_counter() - t0) * 1000
    result.stages["reranker"] = reranker.name
    # The ranked candidates, not the pre-rerank ones: "considered" has to mean
    # the order a reviewer would see if the cut-off moved, and it is what an
    # evaluation scores to a depth greater than final_k.
    result.considered = ranked

    # A weak best candidate is not evidence. Abstaining is a supported
    # answer; reaching for the best of a bad set is not.
    kept: list[Scored] = []
    words = 0
    for candidate in ranked:
        if candidate.score < cfg.min_evidence_score:
            break
        count = len(candidate.chunk.text.split())
        if words + count > cfg.retrieval.context_word_budget and kept:
            break
        kept.append(candidate)
        words += count
        if len(kept) >= cfg.retrieval.final_k:
            break

    result.selected = kept
    result.context_words = words
    result.stages["selected"] = len(kept)
    result.timings_ms = {k: round(v, 2) for k, v in timings.items()}
    result.timings_ms["total"] = round(sum(timings.values()), 2)
    return result
