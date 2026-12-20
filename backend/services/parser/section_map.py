"""Turn an offer document's contents page into a section -> page-range map.

This is what makes routing possible. A field is sent to the two to ten pages
that can hold it, never to all 554. Accuracy comes from narrowing the
question, not from searching harder.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from backend.services.parser.pdf_parser import ParsedDocument, build_page_labels, invert_labels

#: Characters a contents entry may contain besides letters and digits.
#:
#: The dashes are the point. This document writes "SECTION II - RISK FACTORS"
#: with an en dash and "SECTION VII - OUR GROUP COMPANIES" with a hyphen, in
#: the same list. A pattern that admits only the hyphen drops every entry
#: written with the other -- which here meant the whole of the risk factors,
#: sixty-three pages of it, was absent from the map and no field could be
#: routed into it. A typographic character decided what the system could see.
_TITLE_CHARS = r"A-Z0-9 ,'‘’–—−\-&():/\."

#: "BASIS FOR OFFER PRICE ...................... 138"
_TOC_LINE = re.compile(
    rf"^\s*(?P<title>[A-Z][{_TITLE_CHARS}]{{6,}}?)\s*\.{{4,}}\s*(?P<page>\d{{1,4}})\s*$")
_TOC_LOOSE = re.compile(
    rf"^\s*(?P<title>[A-Z][{_TITLE_CHARS}]{{6,}}?)\s{{2,}}(?P<page>\d{{1,4}})\s*$")

#: A contents entry too long for one line wraps, and the leader dots sit on
#: the second line. "MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL
#: CONDITION AND RESULTS OF" then "OPERATIONS ........ 405" would be filed
#: under "OPERATIONS", which no one looking for the discussion and analysis
#: would ever search for. A preceding line in capitals, with no page number
#: of its own, is the head of the entry below it.
_TOC_HEAD = re.compile(rf"^\s*(?P<head>[A-Z][{_TITLE_CHARS}]{{6,}})\s*$")

#: The same wrap, broken the other way: the title fills its line exactly and
#: the leader dots and the page number are pushed alone onto the next one.
#:
#: Tonbo's contents page wraps "MANAGEMENT'S DISCUSSION AND ANALYSIS ...
#: RESULTS OF" / "OPERATIONS ....... 405", which _TOC_HEAD handles. Atomberg's
#: prints the whole title on one line and then " ......... 441" on the next,
#: and that line has no title for _TOC_LINE to find. The entry was dropped
#: entirely, so the forty-one pages of the discussion and analysis were absent
#: from the map and EBITDA had no section to be routed into. Which of the two
#: ways a title wraps is a typesetting accident, so both have to be read.
_TOC_TAIL = re.compile(r"^\s*\.{4,}\s*(?P<page>\d{1,4})\s*$")

#: The contents page's own heading is a heading, not the head of the entry
#: below it, so it is never glued onto the first section's title.
_NOT_A_HEAD = {"TABLE OF CONTENTS", "CONTENTS", "INDEX", "TERM DESCRIPTION"}


@dataclass
class Section:
    title: str
    printed_start: int
    printed_end: int
    pdf_start: int
    pdf_end: int

    def to_dict(self) -> dict:
        return asdict(self)


def find_toc_pages(doc: ParsedDocument, search_limit: int = 15) -> list[int]:
    pages = []
    for page in doc.pages(1, min(search_limit, doc.page_count)):
        upper = page.text.upper()
        if "TABLE OF CONTENTS" in upper:
            pages.append(page.number)
        elif pages and len(_collect(page.text)) >= 3:
            pages.append(page.number)   # contents continuing onto the next page
        elif pages:
            break
    return pages


def _collect(text: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    pending_head: str | None = None
    for raw in text.split("\n"):
        line = raw.rstrip()
        m = _TOC_LINE.match(line) or _TOC_LOOSE.match(line)
        if not m:
            # a line of nothing but leader dots and a page number finishes the
            # title remembered from the line above it
            tail = _TOC_TAIL.match(line)
            if tail and pending_head and not pending_head.endswith("."):
                page = int(tail.group("page"))
                if len(pending_head) >= 6 and page > 0:
                    out.append((pending_head, page))
                pending_head = None
                continue
            head = _TOC_HEAD.match(line)
            # remember a bare line of capitals; it may be the head of a
            # wrapped entry. Anything else clears it, so an unrelated
            # heading is never glued onto the next title.
            pending_head = None
            if head:
                candidate = re.sub(r"\s+", " ", head.group("head")).strip(" .")
                if candidate.upper() not in _NOT_A_HEAD:
                    pending_head = candidate
            continue
        title = re.sub(r"\s+", " ", m.group("title")).strip(" .")
        page = int(m.group("page"))
        if len(title) < 6 or page <= 0:
            pending_head = None
            continue
        if pending_head and not pending_head.endswith("."):
            title = f"{pending_head} {title}"
        pending_head = None
        out.append((title, page))
    return out


def build_section_map(doc: ParsedDocument) -> list[Section]:
    """Sections in document order, each with the page range it spans."""
    labels = build_page_labels(doc)
    inverse = invert_labels(labels)
    last_printed = max(labels.values())

    entries: list[tuple[str, int]] = []
    seen: set[str] = set()
    for n in find_toc_pages(doc):
        for title, page in _collect(doc.page(n).text):
            key = title.upper()
            if key in seen:
                continue
            seen.add(key)
            entries.append((title, page))

    # A contents list runs forward; anything out of order is a stray match.
    cleaned: list[tuple[str, int]] = []
    for title, page in entries:
        if cleaned and page < cleaned[-1][1]:
            continue
        cleaned.append((title, page))

    sections: list[Section] = []
    for i, (title, start) in enumerate(cleaned):
        end = cleaned[i + 1][1] - 1 if i + 1 < len(cleaned) else last_printed
        if end < start:
            end = start
        sections.append(
            Section(
                title=title,
                printed_start=start,
                printed_end=end,
                pdf_start=_pdf_for(inverse, start, doc.page_count),
                pdf_end=_pdf_for(inverse, end, doc.page_count),
            )
        )
    return sections


def _pdf_for(inverse: dict[int, int], printed: int, page_count: int) -> int:
    if printed in inverse:
        return inverse[printed]
    # the page prints no number of its own: take the nearest one that does
    for delta in range(1, 12):
        if printed - delta in inverse:
            return min(page_count, inverse[printed - delta] + delta)
        if printed + delta in inverse:
            return max(1, inverse[printed + delta] - delta)
    return min(max(1, printed), page_count)


def find_section(sections: list[Section], *needles: str) -> Section | None:
    """First section whose title contains every needle."""
    wanted = [n.upper() for n in needles]
    for s in sections:
        upper = s.title.upper()
        if all(w in upper for w in wanted):
            return s
    return None


def pages_for(sections: list[Section], *needles: str, limit: int = 12) -> list[int]:
    """PDF pages of the matching section, capped so a prompt stays small."""
    s = find_section(sections, *needles)
    if not s:
        return []
    span = list(range(s.pdf_start, min(s.pdf_end, s.pdf_start + limit - 1) + 1))
    return span
