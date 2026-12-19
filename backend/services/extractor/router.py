"""Choose the pages a field is read from.

A section can run to eighty pages, so naming the section is not enough. We
score the pages inside it against the words the field is written with and
send only the best handful. The model still sees a small, targeted window.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.services.extractor.field_catalogue import FieldSpec
from backend.services.parser.pdf_parser import ParsedDocument, normalise_text
from backend.services.parser.section_map import Section, find_section

#: Pages handed to the model for one field.
MAX_PAGES = 6
#: Pages scanned while scoring. Bounded so a wide section stays cheap.
MAX_SCAN = 120

#: A section name the catalogue may use for the pages before the first
#: section: the cover, the contents, the front matter.
#:
#: The issuer's name, the exchanges it is listing on, the lead managers and
#: the registrar are all printed on the cover page, which belongs to no
#: section and therefore cannot be named by one. Without a way to say "the
#: front", those fields were routed into whichever section mentioned them in
#: passing, and a correct citation of page 1 was rejected as out of scope.
FRONT_MATTER = "FRONT MATTER"
#: How many pages at the front the token covers.
FRONT_MATTER_PAGES = 4

#: A document of at most this many pages is sent whole rather than scored.
WHOLE_DOCUMENT_PAGES = 12

_STOP = {
    "the", "a", "an", "of", "for", "and", "or", "to", "in", "on", "at", "as",
    "its", "it", "is", "are", "was", "were", "be", "been", "by", "with", "that",
    "this", "from", "which", "if", "any", "one", "each", "per", "has", "have",
    "value", "total", "number", "name", "names", "details", "line", "say",
    "exactly", "printed", "quote", "stated", "disclosed", "aggregate",
}

_PERIOD_TERMS = {
    "FY2026": ["march 31 2026", "fiscal 2026", "fy 2026", "year ended march 31 2026"],
    "FY2025": ["march 31 2025", "fiscal 2025", "fy 2025", "year ended march 31 2025"],
    "FY2024": ["march 31 2024", "fiscal 2024", "fy 2024", "year ended march 31 2024"],
    "Q2FY2027": ["september 30 2026", "quarter ended", "30.09.2026"],
    "Q1FY2027": ["june 30 2026", "three month period ended june 30 2026", "three months ended june 30 2026"],
}


@dataclass
class Route:
    pages: list[int]
    sections_used: list[str]
    scored: bool
    #: The same pages, most promising first.
    ranked: list[int] = field(default_factory=list)


def _terms(spec: FieldSpec) -> list[str]:
    """Distinctive words for this field, longest first."""
    text = f"{spec.label} {spec.hint}"
    words = [w for w in re.findall(r"[a-z]{3,}", normalise_text(text)) if w not in _STOP]
    seen, out = set(), []
    for w in sorted(words, key=len, reverse=True):
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out[:12]


#: A statement title identifies the right table; loose words do not. Every
#: page of a financial section mentions "profit" and "March 31, 2026", so
#: those must not outweigh "statement of profit and loss".
W_LOCATE, W_PERIOD, W_TERM = 8.0, 2.0, 1.0


def _score_page(
    haystack: str, terms: list[str], period_terms: list[str], locate: list[str]
) -> float:
    score = sum(W_LOCATE for phrase in locate if phrase in haystack)
    score += sum(W_PERIOD for p in period_terms if p in haystack)
    score += sum(W_TERM for t in terms if t in haystack)
    return score


def route_field(
    doc: ParsedDocument,
    spec: FieldSpec,
    sections: list[Section],
    page_cache: dict[int, str] | None = None,
) -> Route:
    """Pick up to MAX_PAGES pages for `spec`."""
    cache = page_cache if page_cache is not None else {}
    candidates: list[int] = []
    used: list[str] = []

    for needle in spec.sections:
        if needle.upper() == FRONT_MATTER:
            used.append(FRONT_MATTER)
            for p in range(1, min(FRONT_MATTER_PAGES, doc.page_count) + 1):
                if p not in candidates:
                    candidates.append(p)
            continue
        sec = find_section(sections, needle)
        if not sec:
            continue
        used.append(sec.title)
        span = range(sec.pdf_start, min(sec.pdf_end, doc.page_count) + 1)
        for p in span:
            if p not in candidates:
                candidates.append(p)

    if not candidates:
        candidates = list(range(1, min(40, doc.page_count) + 1))

    terms = _terms(spec)
    period_terms = _PERIOD_TERMS.get(spec.period or "", [])
    locate = [normalise_text(x) for x in spec.locate]

    def rank(pages: list[int]) -> list[tuple[float, int]]:
        out: list[tuple[float, int]] = []
        for p in pages:
            if p not in cache:
                cache[p] = normalise_text(doc.page(p).text)
            out.append((_score_page(cache[p], terms, period_terms, locate), p))
        return sorted(out, key=lambda t: (-t[0], t[1]))

    if len(candidates) <= MAX_PAGES:
        return Route(candidates, used, scored=False,
                     ranked=[p for _, p in rank(candidates)])

    # A document short enough to read whole is read whole. Scoring exists to
    # avoid sending a 554-page prospectus; applied to a seven-page allocation
    # letter it drops a page for no gain, and the page it dropped held the
    # totals row. Narrowing is only worth its risk when there is a lot to
    # narrow.
    if candidates == list(range(1, doc.page_count + 1)) \
            and doc.page_count <= WHOLE_DOCUMENT_PAGES:
        return Route(candidates, used or ["whole document"], scored=False,
                     ranked=[p for _, p in rank(candidates)])

    scored = rank(candidates[:MAX_SCAN])
    best = [p for s, p in scored[:MAX_PAGES] if s > 0]
    if not best:
        best = candidates[:MAX_PAGES]
    return Route(sorted(best), used, scored=True, ranked=best)
