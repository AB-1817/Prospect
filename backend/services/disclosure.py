"""What the document says about litigation, related parties and the audit.

A quantitative check has a number or it does not. A qualitative one has a
worse failure mode: finding no passage about litigation and reporting the
company as clear. The two are not the same, and a committee that cannot tell
them apart has been actively misled rather than merely left uninformed.

So nothing here reports a verdict. It reports which of five states the
evidence is in, and shows the sentence behind it:

    DISCLOSED_NONE          the document says there are none, in a sentence
                            the gate verified on the page
    DISCLOSED_ITEMS_FOUND   the document says there are some, or gives an
                            amount
    NEEDS_REVIEW            something was read and the gate refused it, or
                            the sentence is not plain enough to classify
    NO_DISCLOSURE_FOUND     the pages were read and nothing was found. Not
                            the same as "there are none"
    NOT_ASSESSED            nobody looked: no reading was attempted at all

The two sentences a prospectus uses are close enough to matter. "There are
no outstanding criminal proceedings" is a statement that there are none.
"Except as stated below, there is no outstanding material civil litigation"
is a statement that there are some, and the committee has to read what
follows. Only phrasing this plain is classified; anything else is
NEEDS_REVIEW, with the sentence attached for a person to read.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

DISCLOSED_NONE = "DISCLOSED_NONE"
DISCLOSED_ITEMS_FOUND = "DISCLOSED_ITEMS_FOUND"
NEEDS_REVIEW = "NEEDS_REVIEW"
NO_DISCLOSURE_FOUND = "NO_DISCLOSURE_FOUND"
NOT_ASSESSED = "NOT_ASSESSED"

#: Never read as reassurance, whatever the state.
MEANING = {
    DISCLOSED_NONE: "the document states there are none",
    DISCLOSED_ITEMS_FOUND: "the document discloses one or more; read them",
    NEEDS_REVIEW: "a reading was made but could not be relied on; read the page",
    NO_DISCLOSURE_FOUND: "the pages read did not state either way. This is "
                         "not a finding that there are none",
    NOT_ASSESSED: "no reading was attempted for this",
}

#: A carve-out: whatever precedes it, items follow.
_EXCEPT = re.compile(r"except as (stated|disclosed|set out|mentioned)|"
                     r"save as (stated|disclosed)|other than as (stated|disclosed)",
                     re.I)

#: A plain denial.
_NONE = re.compile(r"\b(there (are|is) no|no outstanding|nil\b|none\b|"
                   r"have not been any|has not been any)\b", re.I)

#: A plain admission.
_SOME = re.compile(r"\bas (stated|set out|disclosed) below\b|"
                   r"\bset out in the table below\b|"
                   r"\b(the following|set out below|as follows)\b", re.I)


def _decisive(evidence: list[dict], state: str) -> dict | None:
    """The piece of evidence that put the area in this state.

    Showing the first one instead was misleading: an area is "items found"
    because of one sentence, and quoting a different category's denial
    underneath that heading reads as a contradiction.
    """
    for item in evidence:
        if classify(item.get("text")) == state:
            return item
    return evidence[0] if evidence else None


@dataclass
class Area:
    """One qualitative area, and what the document says about it."""

    key: str
    title: str
    state: str
    detail: str
    #: Where an analyst reads it themselves, whatever the state.
    read_it_at: str = ""
    evidence: list[dict] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    @property
    def meaning(self) -> str:
        return MEANING[self.state]

    @property
    def decisive(self) -> dict | None:
        return _decisive(self.evidence, self.state)

    def to_dict(self) -> dict:
        return {**asdict(self), "meaning": self.meaning}


def classify(text: str | None) -> str:
    """Which state a single verified sentence puts its category in."""
    if not text or not text.strip():
        return NEEDS_REVIEW
    body = " ".join(text.split())
    # Order matters: "Except as stated below, there is no outstanding ..."
    # contains a denial, and it is not one.
    if _EXCEPT.search(body) or _SOME.search(body):
        return DISCLOSED_ITEMS_FOUND
    if _NONE.search(body):
        return DISCLOSED_NONE
    return NEEDS_REVIEW


#: Each area, the fields that speak to it, and where a person reads it.
AREAS: tuple[tuple[str, str, tuple[str, ...], str, tuple[str, ...]], ...] = (
    ("litigation", "Litigation",
     ("litigation_criminal_company", "litigation_civil_company",
      "litigation_statutory_company"),
     "Outstanding Litigation and Material Developments",
     ("What is the amount involved, and against whom?",
      "Is any of it material to the issue, and is it provided for?")),
    ("related_party", "Related-party transactions",
     ("related_party_summary",),
     "the related-party note to the restated financial statements",
     ("How much of revenue and cost is with related parties?",
      "Are the terms at arm's length, and who approved them?")),
    ("audit_opinion", "Audit qualifications",
     ("audit_qualifications",),
     "the auditors' examination report",
     ("Does the qualification affect a figure in this note?",
      "What is management's response, and does the committee accept it?")),
)


def assess(ap, readings: dict[str, str]) -> list[Area]:
    """The state of every qualitative area for one case.

    `readings` maps a field key to what the extraction did with it:
    "verified", "failed", "missing", or absent entirely when no reading was
    attempted. The appraisal supplies the verified text and its citation.
    """
    out: list[Area] = []
    for key, title, fields, where, questions in AREAS:
        states, evidence = [], []
        for name in fields:
            fact = ap.fact(name)
            status = readings.get(name)
            if fact is not None:
                states.append(classify(fact.text or
                                       (str(fact.value) if fact.value is not None
                                        else "")))
                evidence.append({
                    "field": name, "label": fact.label,
                    "text": fact.text or (format(fact.value, "f")
                                          if fact.value is not None else ""),
                    "document": fact.source_doc, "page": fact.page,
                    "quote": (fact.quote or "")[:300]})
            elif status == "failed":
                states.append(NEEDS_REVIEW)
            elif status == "missing":
                states.append(NO_DISCLOSURE_FOUND)
            else:
                states.append(NOT_ASSESSED)
        out.append(Area(key=key, title=title, state=_worst(states),
                        detail=_detail(states, fields), read_it_at=where,
                        evidence=evidence, questions=list(questions)))
    return out


#: Worst first: a single category needing review colours the whole area,
#: and an area is only "none disclosed" when every category says so.
_RANK = (DISCLOSED_ITEMS_FOUND, NEEDS_REVIEW, NOT_ASSESSED,
         NO_DISCLOSURE_FOUND, DISCLOSED_NONE)


def _worst(states: list[str]) -> str:
    if not states:
        return NOT_ASSESSED
    return min(states, key=lambda s: _RANK.index(s))


def _detail(states: list[str], fields: tuple[str, ...]) -> str:
    counted = {s: states.count(s) for s in set(states)}
    parts = [f"{n} of {len(fields)} {s.lower().replace('_', ' ')}"
             for s, n in sorted(counted.items())]
    return "; ".join(parts)
