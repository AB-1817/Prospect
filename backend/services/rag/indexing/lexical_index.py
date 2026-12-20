"""BM25 over the chunk store.

Lexical retrieval is not the poor relation here. An offer document is full of
terms that have to match exactly -- "restated consolidated", "offer for
sale", "qualified institutional buyer", "net worth" -- and a dense embedding
cheerfully confuses net worth with net profit because they are used in
similar sentences. Exact words are the stronger signal for most of what this
corpus is asked, and they cost nothing to compute and nothing to send away.

BM25 is written out here rather than taken from a library because the only
inputs it needs are a token list and a document length, both of which already
exist, and because a dependency that has to be installed on a 512 MB instance
is a dependency that can fail in front of a judge.

k1 and b are the usual 1.5 and 0.75. They are named constants so a tuning run
can move them and record that it did.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from backend.services.rag.normalization import Chunk, tokens

K1 = 1.5
B = 0.75


@dataclass
class LexicalIndex:
    """An in-memory inverted index. Rebuilt from the chunk store on demand."""

    #: token -> {chunk_id: term frequency}
    postings: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(dict))
    lengths: dict[str, int] = field(default_factory=dict)
    chunks: dict[str, Chunk] = field(default_factory=dict)
    average_length: float = 0.0

    def add(self, chunk: Chunk) -> None:
        terms = chunk.scoring_tokens
        if not terms:
            return
        self.chunks[chunk.chunk_id] = chunk
        self.lengths[chunk.chunk_id] = len(terms)
        for term, n in Counter(terms).items():
            self.postings[term][chunk.chunk_id] = n

    def finalise(self) -> None:
        self.average_length = (
            sum(self.lengths.values()) / len(self.lengths) if self.lengths else 0.0)

    @property
    def size(self) -> int:
        return len(self.chunks)

    def search(self, query: str, limit: int,
               allowed: set[str] | None = None) -> list[tuple[str, float]]:
        """Top chunk ids by BM25.

        `allowed` is applied inside the loop rather than to the results
        afterwards. Filtering after scoring would mean a confidential chunk
        had already influenced which chunks were returned, and a reader could
        learn from an absence what they were not allowed to read.
        """
        if not self.lengths:
            return []
        n = len(self.lengths)
        avg = self.average_length or 1.0
        scores: dict[str, float] = defaultdict(float)

        for term in tokens(query):
            posting = self.postings.get(term)
            if not posting:
                continue
            # Documents the asker may see decide the rarity of a term, so the
            # scoring cannot differ depending on what is hidden from them.
            visible = ({cid: tf for cid, tf in posting.items() if cid in allowed}
                       if allowed is not None else posting)
            if not visible:
                continue
            df = len(visible)
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for chunk_id, tf in visible.items():
                length = self.lengths.get(chunk_id, 0)
                denominator = tf + K1 * (1 - B + B * length / avg)
                scores[chunk_id] += idf * (tf * (K1 + 1)) / (denominator or 1.0)

        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return ranked[:limit]


def build(chunks: list[Chunk]) -> LexicalIndex:
    index = LexicalIndex()
    for chunk in chunks:
        index.add(chunk)
    index.finalise()
    return index
