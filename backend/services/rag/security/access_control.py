"""Who may see which chunk, decided before anything is scored.

Prospect already answers this question for documents: `routers/deps.py` maps
a classification to the lowest role that may read it, and the page viewer and
the download route enforce it. A chunk is a piece of a document, so it
inherits the document's classification exactly -- and so does an embedding of
it, which is why a confidential document is never sent to a remote embedding
service.

Two mistakes this file exists to prevent:

*Filtering after retrieval.* If a confidential chunk is scored and then
dropped, it has already changed which other chunks ranked where, and a reader
can infer from a gap that something was withheld. The visible set is computed
first and the search is run inside it.

*Reaching across cases.* Membership of a case is `RunDocument`, and research
is scoped to one case. Without that, a question about one issuer could be
answered from another issuer's prospectus -- the single worst failure
available to this feature.
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.models.core import Confidentiality
from backend.routers.deps import MAY_READ, Caller
from backend.services.auth import ROLES
from backend.services.rag.normalization import Chunk


@dataclass(frozen=True)
class Scope:
    """The slice of the corpus one request is allowed to search."""

    case_id: str
    role: str
    user_id: int
    #: Set when the case has a decision date: a document published after it
    #: takes no part, exactly as in the appraisal engine.
    as_of: str | None = None

    @property
    def level(self) -> int:
        return ROLES.index(self.role) if self.role in ROLES else 0

    def may_read(self, confidentiality: str) -> bool:
        try:
            needed = MAY_READ[Confidentiality(confidentiality)]
        except (KeyError, ValueError):
            return False            # an unknown classification is not readable
        return self.level >= ROLES.index(needed)

    def cache_key(self) -> str:
        """Scope is part of every cache key, so one role's answer is never
        served to another."""
        return f"{self.case_id}|{self.role}|{self.as_of or '-'}"


def scope_for(caller: Caller, case_id: str, as_of: str | None = None) -> Scope:
    return Scope(case_id=case_id, role=caller.role, user_id=caller.id, as_of=as_of)


def visible(chunks: dict[str, Chunk], scope: Scope) -> set[str]:
    """The chunk ids this scope may search. Computed before scoring."""
    out: set[str] = set()
    for chunk_id, chunk in chunks.items():
        if chunk.case_id != scope.case_id:
            continue
        if not scope.may_read(chunk.confidentiality):
            continue
        if scope.as_of and chunk.published_on and chunk.published_on > scope.as_of:
            # Nothing the day did not know, the same rule the appraisal uses.
            continue
        out.add(chunk_id)
    return out


def withheld_summary(chunks: dict[str, Chunk], scope: Scope) -> dict:
    """What was kept back, counted but never quoted.

    A reader is told that something exists and was not shown, which is a
    different statement from "there is nothing", and the distinction is the
    same one `disclosure.py` makes. The titles are not given, because that
    would leak the thing being withheld.
    """
    by_reason: dict[str, int] = {}
    for chunk in chunks.values():
        if chunk.case_id != scope.case_id:
            continue
        if not scope.may_read(chunk.confidentiality):
            by_reason["classification"] = by_reason.get("classification", 0) + 1
        elif scope.as_of and chunk.published_on and chunk.published_on > scope.as_of:
            by_reason["published_after_the_decision_date"] = (
                by_reason.get("published_after_the_decision_date", 0) + 1)
    return by_reason
