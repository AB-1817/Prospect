"""Check an answer against the evidence it claims, after it is written.

This is the gate, applied to prose. The extraction pipeline refuses a figure
whose sentence is not on the cited page; this refuses a *sentence* whose
figures and claims are not in the evidence it was given. Both are
deterministic and neither asks a model whether it was telling the truth.

The strongest check available without an entailment model is also the one
that matters most in this corpus: **every figure in a generated sentence must
appear in the evidence that sentence cites.** A fabricated number is the
failure mode with real consequences in an investment note, and a figure is
exactly checkable. A sentence carrying a figure that no cited chunk contains
is removed from the answer and reported, whatever else is true of it.

`services/claims.py` already does this for the IC Note's narrative. This is
the same rule in the research path, and it is deliberately the same rule: two
different standards for what counts as a supported sentence would be a defect
in itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.services.rag.normalization import fold

_FIGURE = re.compile(r"\(?-?\d[\d,]*(?:\.\d+)?\)?%?")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")

#: Figures that are ordinary prose rather than evidence: years, small counts,
#: list numbering. Requiring "2026" to appear verbatim would reject correct
#: sentences for no gain.
_IGNORE = {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10"}


def _figures(text: str) -> set[str]:
    out: set[str] = set()
    for raw in _FIGURE.findall(text or ""):
        cleaned = raw.strip("()%").replace(",", "")
        if not cleaned or cleaned in _IGNORE:
            continue
        if re.fullmatch(r"-?(19|20)\d\d", cleaned):     # a year
            continue
        out.add(cleaned.lstrip("-"))
    return out


@dataclass
class ClaimCheck:
    sentence: str
    supported: bool
    reason: str = ""
    cited_chunk_ids: list[str] = field(default_factory=list)
    unsupported_figures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "sentence": self.sentence,
            "supported": self.supported,
            "reason": self.reason,
            "cited_chunk_ids": self.cited_chunk_ids,
            "unsupported_figures": self.unsupported_figures,
        }


@dataclass
class GroundingReport:
    claims: list[ClaimCheck] = field(default_factory=list)
    #: Claims whose figures were all found in the cited evidence.
    supported: int = 0
    unsupported: int = 0

    @property
    def faithfulness(self) -> float | None:
        total = self.supported + self.unsupported
        return (self.supported / total) if total else None

    def to_dict(self) -> dict:
        return {
            "claims": [c.to_dict() for c in self.claims],
            "supported": self.supported,
            "unsupported": self.unsupported,
            "faithfulness": (None if self.faithfulness is None
                             else round(self.faithfulness, 4)),
        }


def validate(answer: str, evidence: list) -> GroundingReport:
    """Check each sentence of `answer` against the chunks in `evidence`.

    `evidence` is the list of `Scored` results actually given to the model.
    A sentence is checked against all of them rather than against the one it
    names, because a model's own citation marker is not itself evidence.
    """
    pool = " \n".join(fold(s.chunk.text) for s in evidence)
    pool_figures: set[str] = set()
    for s in evidence:
        pool_figures |= _figures(s.chunk.text)

    report = GroundingReport()
    for sentence in _SENTENCE.split((answer or "").strip()):
        sentence = sentence.strip()
        if len(sentence.split()) < 3:
            continue
        missing = sorted(_figures(sentence) - pool_figures)
        if missing:
            report.claims.append(ClaimCheck(
                sentence=sentence, supported=False,
                reason=("a figure in this sentence appears in none of the "
                        "evidence it was given"),
                unsupported_figures=missing))
            report.unsupported += 1
            continue
        # No figure to check: require some lexical footing in the evidence so
        # a wholly invented clause is still caught.
        words = {w for w in fold(sentence).split() if len(w) > 4}
        if words and not (len(words & set(pool.split())) / len(words)) >= 0.3:
            report.claims.append(ClaimCheck(
                sentence=sentence, supported=False,
                reason="this sentence has little footing in the evidence given"))
            report.unsupported += 1
            continue
        report.claims.append(ClaimCheck(sentence=sentence, supported=True))
        report.supported += 1
    return report


def strip_unsupported(answer: str, report: GroundingReport) -> tuple[str, list[str]]:
    """Remove the sentences that failed, and say which were removed."""
    removed = [c.sentence for c in report.claims if not c.supported]
    kept = [c.sentence for c in report.claims if c.supported]
    return " ".join(kept), removed
