"""When to decline, and how to say so.

Abstention is a feature of this subsystem, not a failure of it. The corpus is
one issuer's filings; a great many reasonable questions have no answer in it,
and the useful response to those is to say so. An assistant that always
produces a paragraph is one whose paragraphs cannot be trusted, because the
reader has no way to tell the supported ones from the rest.

Prospect already makes this distinction for disclosures: "the pages were read
and said neither" is a different state from "the document says there are
none", and from "nobody looked". The same three states apply here.
"""

from __future__ import annotations

from dataclasses import dataclass

NOT_LOOKED = "nothing_indexed"
NOTHING_FOUND = "no_supporting_evidence"
TOO_WEAK = "evidence_too_weak"
WITHHELD = "evidence_withheld_by_classification"
ANSWERABLE = "answerable"


@dataclass(frozen=True)
class Decision:
    state: str
    message: str

    @property
    def should_answer(self) -> bool:
        return self.state == ANSWERABLE


def decide(result, min_chunks: int = 1) -> Decision:
    """Whether the retrieved evidence supports attempting an answer."""
    if not result.stages.get("visible_chunks"):
        withheld = result.withheld.get("classification", 0)
        if withheld:
            return Decision(
                WITHHELD,
                "Every document in this case that could bear on the question "
                "is classified above your role. Nothing was read, and no "
                "inference is offered about what it might say.")
        return Decision(
            NOT_LOOKED,
            "No documents are indexed for this case, so nothing was searched. "
            "This is not a finding that the documents are silent.")

    if not result.selected:
        return Decision(
            NOTHING_FOUND,
            "No passage in this case's documents supports an answer to this "
            "question. The documents were searched and nothing relevant was "
            "found, which is different from the documents stating that there "
            "is nothing to report.")

    if len(result.selected) < min_chunks:
        return Decision(
            TOO_WEAK,
            "The passages found are too weakly related to the question to be "
            "offered as evidence.")

    return Decision(ANSWERABLE, "")
