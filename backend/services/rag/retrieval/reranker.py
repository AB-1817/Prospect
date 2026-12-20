"""Reorder fused candidates on evidence quality, deterministically.

There is no cross-encoder here, and the reason is stated rather than hidden:
a cross-encoder means torch and a few hundred megabytes of model, and the API
runs on a 512 MB instance. Shipping one would trade a working demonstration
for a better-sounding architecture.

What this ranks on instead is not a consolation prize. It is the information
an offer document actually makes available, and that a cross-encoder trained
on web passages would not know:

* **the source hierarchy** Prospect already defines -- a prospectus outranks
  a portal snapshot on the same sentence, and that is a rule of the domain,
  not a guess about language;
* **the period** -- a question about FY2026 answered from the FY2025 column
  is the single failure this whole system exists to prevent, so a chunk whose
  text carries the asked-for period is ranked above one that does not;
* **exact term overlap** on the rare words of the question;
* **structure** -- a table row group that still carries its headings is
  better evidence for a figure question than loose prose that mentions it.

`Reranker` is an interface. A cross-encoder implementing it can be dropped in
where the deployment affords one, and the evaluation harness will say whether
it beat this.
"""

from __future__ import annotations

import re
from typing import Protocol

from backend.services.rag.retrieval.fusion import Scored
from backend.services.rag.retrieval.query_classifier import QueryPlan
from backend.services.rag.normalization import tokens

#: The hierarchy from the field catalogue: which document is authoritative
#: for a statement about the issuer. Lower is better.
SOURCE_RANK: dict[str, int] = {
    "rhp": 0, "exchange": 1, "price_band_ad": 2, "anchor": 3,
    "results": 3, "rating": 4, "policy": 5, "snapshot": 6,
    "template": 8, "previous_note": 8,
}


class Reranker(Protocol):
    name: str

    def rerank(self, plan: QueryPlan, results: list[Scored]) -> list[Scored]:
        ...


def _period_forms(period: str) -> set[str]:
    """The ways a page may print the period a question named."""
    p = period.upper().replace(" ", "")
    out = {p}
    m = re.match(r"FY(20\d\d)", p)
    if m:
        year = int(m.group(1))
        out |= {f"FY{year}", f"FY{year % 100:02d}", f"{year - 1}-{year % 100:02d}",
                f"MARCH31,{year}", f"MARCH{year}"}
    return out


class EvidenceReranker:
    """Deterministic, explainable, and free to run."""

    name = "evidence-reranker-1.0.0"

    def rerank(self, plan: QueryPlan, results: list[Scored]) -> list[Scored]:
        if not results:
            return results
        query_terms = set(tokens(plan.original))
        wanted_periods: set[str] = set()
        for period in plan.periods:
            wanted_periods |= _period_forms(period)

        best = max((r.score for r in results), default=1.0) or 1.0
        for result in results:
            chunk = result.chunk
            text_upper = re.sub(r"\s+", "", chunk.text.upper())
            overlap = (len(query_terms & set(chunk.scoring_tokens))
                       / (len(query_terms) or 1))

            # Start from the fused rank, scaled so the components below move
            # it rather than replace it.
            score = result.score / best

            authority = SOURCE_RANK.get(chunk.doc_type, 7)
            score += 0.12 * (1.0 - authority / 8.0)
            score += 0.35 * overlap

            if wanted_periods:
                if any(form in text_upper for form in wanted_periods):
                    score += 0.30
                else:
                    # Not excluded: a page may state the period in a heading
                    # this chunk does not carry. Ranked below one that proves
                    # it, which is the whole point.
                    score -= 0.10

            if plan.prefer_doc_types and chunk.doc_type in plan.prefer_doc_types:
                score += 0.10

            if chunk.kind == "table" and chunk.row_label:
                score += 0.05
            if chunk.is_scanned and (chunk.ocr_confidence or 1.0) < 0.80:
                # Recognised text of poor quality is weaker evidence, and is
                # flagged rather than silently trusted.
                score -= 0.15

            result.scores[self.name] = round(score, 6)
            result.score = score

        ranked = sorted(results, key=lambda r: (-r.score, r.chunk.chunk_id))
        for position, result in enumerate(ranked, start=1):
            result.ranks[self.name] = position
        return ranked
