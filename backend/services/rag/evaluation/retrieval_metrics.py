"""Retrieval metrics, computed over pages rather than chunks.

A page is the unit a label can honestly be written in: a person annotating a
prospectus records the page a figure is printed on, not which of the system's
chunks happens to contain it. Scoring chunks against page labels would make
the number depend on the chunker's settings, so the ranked chunk list is first
collapsed to a ranked page list, keeping each page at the best rank any of its
chunks achieved.

Every function here is pure and takes plain data, so each one is checked
against a hand-computed value in the tests rather than against itself.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from backend.services.rag.normalization import fold

#: (file_name, printed_page) -- what a label and a retrieved chunk have in
#: common.
Page = tuple[str, int]


def pages_in_rank_order(scored: list) -> list[Page]:
    """Collapse a ranked chunk list to a ranked page list, best rank wins."""
    seen: dict[Page, int] = {}
    for position, result in enumerate(scored):
        chunk = result.chunk
        key = (chunk.file_name, chunk.printed_page)
        if key not in seen:
            seen[key] = position
    return [page for page, _ in sorted(seen.items(), key=lambda kv: kv[1])]


def hit_at_k(ranked: list[Page], relevant: set[Page], k: int) -> int:
    """1 if any labelled page is in the top k. Known-item retrieval's
    plainest question: did it find the page at all."""
    return int(any(page in relevant for page in ranked[:k]))


def recall_at_k(ranked: list[Page], relevant: set[Page], k: int) -> float:
    if not relevant:
        return 0.0
    found = sum(1 for page in ranked[:k] if page in relevant)
    return found / len(relevant)


def precision_at_k(ranked: list[Page], relevant: set[Page], k: int) -> float:
    """A **lower bound** on this set: unlabelled pages that are in fact
    relevant are counted as wrong. See `dataset.py`."""
    top = ranked[:k]
    if not top:
        return 0.0
    return sum(1 for page in top if page in relevant) / len(top)


def reciprocal_rank(ranked: list[Page], relevant: set[Page]) -> float:
    for position, page in enumerate(ranked, start=1):
        if page in relevant:
            return 1.0 / position
    return 0.0


def ndcg_at_k(ranked: list[Page], relevant: set[Page], k: int) -> float:
    """Binary-gain NDCG. Shares precision's lower-bound caveat."""
    if not relevant:
        return 0.0
    gain = sum(1.0 / math.log2(position + 1)
               for position, page in enumerate(ranked[:k], start=1)
               if page in relevant)
    ideal = sum(1.0 / math.log2(position + 1)
                for position in range(1, min(len(relevant), k) + 1))
    return gain / ideal if ideal else 0.0


def context_entity_recall(scored: list, entities: list[str]) -> float | None:
    """Share of the entities a usable answer needs that the evidence contains.

    The period is the one that matters: evidence that states a figure without
    the year it belongs to is what produces a confident answer from the wrong
    column. Returns None when a case lists no entities, so the average is not
    diluted by cases that assert nothing.
    """
    if not entities:
        return None
    pool = fold(" \n".join(r.chunk.text for r in scored))
    squashed = pool.replace(" ", "")
    found = 0
    for entity in entities:
        needle = fold(entity).replace(" ", "")
        if needle and needle in squashed:
            found += 1
    return found / len(entities)


@dataclass
class CaseScore:
    case_id: str
    question: str
    category: str
    retrieved: int
    rank_of_first_hit: int | None
    hit_at_1: int
    hit_at_3: int
    hit_at_5: int
    hit_at_10: int
    recall_at_5: float
    recall_at_10: float
    precision_at_5: float
    reciprocal_rank: float
    ndcg_at_10: float
    entity_recall: float | None
    route: str | None = None
    route_as_expected: bool | None = None
    ranked_pages: list[Page] = field(default_factory=list)
    relevant_pages: list[Page] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "case_id": self.case_id, "question": self.question,
            "category": self.category, "retrieved_chunks": self.retrieved,
            "rank_of_first_hit": self.rank_of_first_hit,
            "hit@1": self.hit_at_1, "hit@3": self.hit_at_3,
            "hit@5": self.hit_at_5, "hit@10": self.hit_at_10,
            "recall@5": round(self.recall_at_5, 4),
            "recall@10": round(self.recall_at_10, 4),
            "precision@5": round(self.precision_at_5, 4),
            "reciprocal_rank": round(self.reciprocal_rank, 4),
            "ndcg@10": round(self.ndcg_at_10, 4),
            "entity_recall": (None if self.entity_recall is None
                              else round(self.entity_recall, 4)),
            "route": self.route,
            "route_as_expected": self.route_as_expected,
            "top_pages": [f"{name} p{page}" for name, page in self.ranked_pages[:5]],
            "labelled_pages": [f"{name} p{page}" for name, page in self.relevant_pages],
        }


def score_case(case, scored: list, route: str | None = None) -> CaseScore:
    ranked = pages_in_rank_order(scored)
    relevant = case.relevant_pages
    first = next((i for i, page in enumerate(ranked, start=1) if page in relevant),
                 None)
    return CaseScore(
        case_id=case.case_id, question=case.question, category=case.category,
        retrieved=len(scored), rank_of_first_hit=first,
        hit_at_1=hit_at_k(ranked, relevant, 1),
        hit_at_3=hit_at_k(ranked, relevant, 3),
        hit_at_5=hit_at_k(ranked, relevant, 5),
        hit_at_10=hit_at_k(ranked, relevant, 10),
        recall_at_5=recall_at_k(ranked, relevant, 5),
        recall_at_10=recall_at_k(ranked, relevant, 10),
        precision_at_5=precision_at_k(ranked, relevant, 5),
        reciprocal_rank=reciprocal_rank(ranked, relevant),
        ndcg_at_10=ndcg_at_k(ranked, relevant, 10),
        entity_recall=context_entity_recall(scored, case.entities),
        route=route,
        route_as_expected=(None if case.expected_route is None
                           else route == case.expected_route),
        ranked_pages=ranked, relevant_pages=sorted(relevant))


def aggregate(scores: list[CaseScore]) -> dict:
    """Averages, and the misses named rather than buried in one."""
    if not scores:
        return {"cases": 0}

    def mean(values: list[float]) -> float:
        return sum(values) / len(values) if values else 0.0

    entity = [s.entity_recall for s in scores if s.entity_recall is not None]
    routed = [s for s in scores if s.route_as_expected is not None]
    ranks = [s.rank_of_first_hit for s in scores if s.rank_of_first_hit]

    return {
        "cases": len(scores),
        "hit@1": round(mean([s.hit_at_1 for s in scores]), 4),
        "hit@3": round(mean([s.hit_at_3 for s in scores]), 4),
        "hit@5": round(mean([s.hit_at_5 for s in scores]), 4),
        "hit@10": round(mean([s.hit_at_10 for s in scores]), 4),
        "recall@5": round(mean([s.recall_at_5 for s in scores]), 4),
        "recall@10": round(mean([s.recall_at_10 for s in scores]), 4),
        "precision@5_lower_bound": round(mean([s.precision_at_5 for s in scores]), 4),
        "mrr": round(mean([s.reciprocal_rank for s in scores]), 4),
        "ndcg@10_lower_bound": round(mean([s.ndcg_at_10 for s in scores]), 4),
        "context_entity_recall": (round(mean(entity), 4) if entity else None),
        "context_entity_recall_cases": len(entity),
        "worst_rank_among_hits": max(ranks) if ranks else None,
        "cases_with_no_hit_in_10": [
            {"case_id": s.case_id, "question": s.question,
             "labelled": [f"{n} p{p}" for n, p in s.relevant_pages],
             "returned": [f"{n} p{p}" for n, p in s.ranked_pages[:5]]}
            for s in scores if not s.hit_at_10],
        "route_agreement": (round(mean([float(s.route_as_expected) for s in routed]), 4)
                            if routed else None),
    }
