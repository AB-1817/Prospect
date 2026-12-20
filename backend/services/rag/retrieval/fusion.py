"""Reciprocal rank fusion, and removing the same passage twice.

RRF combines rankings rather than scores, which is the reason to use it here:
BM25 returns an unbounded relevance figure and a cosine similarity returns
something between -1 and 1, and no sensible constant turns one into the
other. Ranks are comparable; raw scores are not. A system that normalised the
two score ranges and added them would be inventing a comparison.

    score(d) = sum over retrievers of 1 / (k + rank(d))

k = 60 damps the top of each list so that one retriever's confident first
place cannot by itself decide the outcome.

Near-duplicate suppression matters more here than in a general corpus,
because the table chunker deliberately repeats a table's headings in every
row group. Those repetitions are correct in the index and wasteful in a
prompt: without this step a context window fills with eight copies of the
same column headings and one row of figures.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.services.rag.normalization import Chunk


@dataclass
class Scored:
    chunk: Chunk
    score: float
    #: Where each retriever placed it, kept for the evidence panel so a
    #: reviewer can see *why* something surfaced.
    ranks: dict[str, int] = field(default_factory=dict)
    scores: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "chunk_id": self.chunk.chunk_id,
            # The passage itself. Evidence mode's whole claim is that the
            # analyst reads the issuer's own words instead of a paraphrase, and
            # it cannot keep that promise if the words are not in the payload.
            # Access control decided visibility before this chunk was scored,
            # so anything reaching here is text this caller may read.
            "text": self.chunk.text,
            "score": round(self.score, 6),
            "ranks": self.ranks,
            "retriever_scores": {k: round(v, 6) for k, v in self.scores.items()},
            "citation": self.chunk.citation(),
        }


def reciprocal_rank_fusion(
    rankings: dict[str, list[tuple[str, float]]],
    chunks: dict[str, Chunk],
    k: int = 60,
) -> list[Scored]:
    """Fuse named rankings of (chunk_id, score) into one list."""
    fused: dict[str, Scored] = {}
    for retriever, ranked in rankings.items():
        for position, (chunk_id, raw) in enumerate(ranked, start=1):
            chunk = chunks.get(chunk_id)
            if chunk is None:
                continue
            entry = fused.get(chunk_id)
            if entry is None:
                entry = Scored(chunk=chunk, score=0.0)
                fused[chunk_id] = entry
            entry.score += 1.0 / (k + position)
            entry.ranks[retriever] = position
            entry.scores[retriever] = raw
    return sorted(fused.values(), key=lambda s: (-s.score, s.chunk.chunk_id))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def suppress_near_duplicates(results: list[Scored],
                             threshold: float = 0.82) -> list[Scored]:
    """Keep the best-ranked copy of a passage and drop the rest.

    Two row groups of one table share their headings and differ in their
    figures, so they are near-identical by word overlap but are *not*
    duplicates: the figures are the evidence. Chunks from the same table are
    therefore compared on the words that differ between them, and only
    collapsed when the figures match too.
    """
    kept: list[Scored] = []
    seen: list[tuple[set[str], Scored]] = []
    for result in results:
        words = set(result.chunk.scoring_tokens)
        duplicate = False
        for other_words, other in seen:
            if _jaccard(words, other_words) < threshold:
                continue
            same_table = (result.chunk.table_id
                          and result.chunk.table_id == other.chunk.table_id)
            if same_table:
                # Headings repeat by design; the figures decide.
                figures = {w for w in words if any(c.isdigit() for c in w)}
                other_figures = {w for w in other_words if any(c.isdigit() for c in w)}
                if _jaccard(figures, other_figures) < threshold:
                    continue
            duplicate = True
            break
        if not duplicate:
            kept.append(result)
            seen.append((words, result))
    return kept
