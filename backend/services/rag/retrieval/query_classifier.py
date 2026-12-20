"""What is being asked, and which machine should answer it.

This is the most important file in the package, and it mostly says *no*.

Prospect already answers exact numerical questions, and it answers them in a
way retrieval cannot match: a figure is read from a named cell, proved
against the page's own row and column headings, and computed in exact decimal
arithmetic. A retriever that returned "profit after tax was 727.57" because
that sentence scored well would be throwing all of that away and dressing the
result up as research.

So a question that asks for a verified figure or a calculated metric is
routed to the existing services and **not** answered from retrieved text.
Retrieval may add the surrounding disclosure as explanation; it may not
supply the number.

The intents are the ones the catalogue and the disclosure engine already
distinguish, so an answer can be handed to the right machine rather than to a
general-purpose one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.services.rag.normalization import SYNONYMS, fold

#: Route: who answers.
QUALITATIVE = "qualitative"        # retrieval answers, with citations
VERIFIED_FIGURE = "verified_figure"  # the extraction store answers
CALCULATED = "calculated"          # the calc engine answers
MIXED = "mixed"                    # both, kept visibly apart

INTENTS: dict[str, tuple[str, ...]] = {
    "company_profile": ("about the company", "what does the company do",
                        "incorporated", "registered office", "history",
                        "company profile", "corporate identity"),
    "business_operations": ("business model", "operations", "products",
                            "manufacturing", "customers", "suppliers",
                            "distribution", "capacity", "revenue streams"),
    "industry_market": ("industry", "market size", "competition", "peers",
                        "market share", "sector", "growth drivers"),
    "financial_disclosure": ("revenue", "profit", "loss", "margin", "ebitda",
                             "net worth", "borrowings", "debt", "cash flow",
                             "financial performance", "earnings"),
    "risk_factors": ("risk", "risks", "risk factors", "what could go wrong",
                     "exposure to", "dependence on", "concentration"),
    "governance": ("board", "directors", "management", "promoter",
                   "key managerial", "governance", "committee"),
    "related_party": ("related party", "related-party", "transactions with",
                      "group company", "subsidiary transactions"),
    "litigation": ("litigation", "legal proceedings", "case", "lawsuit",
                   "criminal", "penalty", "show cause", "tax dispute"),
    "auditor": ("auditor", "audit qualification", "emphasis of matter",
                "qualified opinion", "caro", "audit report"),
    "objects_of_issue": ("objects of the", "use of proceeds", "utilisation",
                         "what will the money", "deployment of funds"),
    "anchor": ("anchor", "anchor investor", "anchor allocation",
               "anchor book"),
    "issue_structure": ("price band", "lot size", "issue size", "fresh issue",
                        "offer for sale", "qib", "retail portion",
                        "issue opens", "issue closes", "listing"),
    "policy_lookup": ("investment policy", "internal limit", "exposure limit",
                      "policy says", "mandate"),
    "reconciliation": ("do the documents agree", "conflict", "discrepancy",
                       "disagree", "reconcile", "contradict"),
}

#: Asking for a figure, not for an explanation of one.
_ASKS_A_FIGURE = re.compile(
    r"(?i)\b(what (is|was) the|how much|how many|state the|give me the|"
    r"value of|amount of|total)\b")

_CALCULATION = re.compile(
    r"(?i)\b(p/?e ratio|price to earnings|growth|cagr|yoy|year on year|"
    r"margin|per cent|percentage change|ratio|multiple|valuation|"
    r"headroom|utilisation)\b")

#: Why a figure is what it is -- an explanation, which retrieval may answer.
_ASKS_WHY = re.compile(
    r"(?i)\b(why|explain|reason|driver|cause|how did|what led to|"
    r"commentary|discussion|management (said|says|attribut))\b")

_PERIOD = re.compile(
    r"(?i)\b(fy\s?20\d\d|20\d\d-\d\d|q[1-4]\s?fy\s?20\d\d|"
    r"(?:three|six|nine) months (?:ended|period)|year ended \d{1,2} \w+ 20\d\d)\b")

_FIGURE = re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")


@dataclass
class QueryPlan:
    original: str
    normalised: str
    intent: str
    route: str
    periods: tuple[str, ...] = ()
    expansions: tuple[str, ...] = ()
    #: Document types worth preferring, from the intent. A filter, not a wall:
    #: it reorders rather than excludes, because a disclosure can appear in a
    #: document the intent did not predict.
    prefer_doc_types: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "original": self.original,
            "intent": self.intent,
            "route": self.route,
            "periods": list(self.periods),
            "expansions": list(self.expansions),
            "prefer_doc_types": list(self.prefer_doc_types),
            "notes": self.notes,
        }


_PREFERRED: dict[str, tuple[str, ...]] = {
    "anchor": ("anchor",),
    "issue_structure": ("exchange", "price_band_ad", "rhp"),
    "policy_lookup": ("policy",),
    "litigation": ("rhp",),
    "auditor": ("rhp",),
    "related_party": ("rhp",),
    "risk_factors": ("rhp",),
}


def _expansions(text: str) -> tuple[str, ...]:
    """Acronyms the question used that the page may spell out, and the
    reverse. Recorded so the evidence panel can show what was added."""
    found: list[str] = []
    words = set(re.findall(r"[a-z&]+", fold(text)))
    for acronym, expansion in SYNONYMS.items():
        if acronym in words:
            found.append(f"{acronym} -> {expansion}")
    return tuple(found)


def classify(query: str) -> QueryPlan:
    text = fold(query)
    intent = "company_profile"
    best = 0
    for name, cues in INTENTS.items():
        hits = sum(1 for cue in cues if cue in text)
        if hits > best:
            intent, best = name, hits
    if best == 0:
        intent = "mixed_analytical"

    periods = tuple(sorted({m.group(0).upper().replace(" ", "")
                            for m in _PERIOD.finditer(query)}))

    asks_figure = bool(_ASKS_A_FIGURE.search(query))
    asks_why = bool(_ASKS_WHY.search(query))
    calculation = bool(_CALCULATION.search(query))

    notes: list[str] = []
    if calculation and not asks_why:
        route = CALCULATED
        notes.append(
            "a computed metric: the calculation engine produces it in exact "
            "decimal arithmetic over verified facts, never the model")
    elif asks_figure and not asks_why:
        route = VERIFIED_FIGURE
        notes.append(
            "a stated figure: answered from the verified extraction store, "
            "where the value carries the cell it was proved in")
    elif asks_why and (calculation or asks_figure or intent == "financial_disclosure"):
        route = MIXED
        notes.append(
            "figures from the verified store, explanation from the documents, "
            "reported separately so one is never mistaken for the other")
    else:
        route = QUALITATIVE

    # A bare figure in the question is usually the reader quoting something
    # to be checked, which is a reconciliation rather than a lookup.
    if _FIGURE.search(query) and intent == "reconciliation":
        route = MIXED

    return QueryPlan(
        original=query,
        normalised=text,
        intent=intent,
        route=route,
        periods=periods,
        expansions=_expansions(query),
        prefer_doc_types=_PREFERRED.get(intent, ()),
        notes=notes,
    )
