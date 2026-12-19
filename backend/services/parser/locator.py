"""Find a quoted sentence on a page and recover the box around it.

This is what turns a model's claim into evidence. If the sentence the model
says it read is not on the page it cited, the value does not exist as far as
the rest of the system is concerned.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from backend.services.parser.pdf_parser import Page, normalise_text


@dataclass
class Match:
    found: bool
    score: float
    matched_text: str = ""
    bbox: dict | None = None
    word_span: tuple[int, int] | None = None
    method: str = "none"


#: Below this the sentence is treated as absent, not merely reworded.
MIN_SCORE = 86.0


def _bbox_for_words(page: Page, first: int, last: int) -> dict | None:
    words = [w for w in page.words if first <= w.idx <= last]
    if not words:
        return None
    return {
        "x0": min(w.x0 for w in words),
        "y0": min(w.y0 for w in words),
        "x1": max(w.x1 for w in words),
        "y1": max(w.y1 for w in words),
        "page_width": page.width,
        "page_height": page.height,
    }


def locate_quote(page: Page, quote: str) -> Match:
    """Locate `quote` on `page`, tolerating hyphenation and line wrapping."""
    needle = normalise_text(quote)
    if len(needle) < 8:
        return Match(False, 0.0, method="quote_too_short")

    hay, owners = page.normalised()
    if not hay:
        return Match(False, 0.0, method="page_empty")

    # 1. the sentence is there verbatim once normalised
    pos = hay.find(needle)
    if pos >= 0:
        first, last = owners[pos], owners[min(pos + len(needle) - 1, len(owners) - 1)]
        return Match(True, 100.0, hay[pos:pos + len(needle)],
                     _bbox_for_words(page, first, last), (first, last), "exact")

    # 2. wording differs slightly; slide a window the length of the quote
    best = _best_window(hay, needle)
    if best and best[2] >= MIN_SCORE:
        s, e, score = best
        first, last = owners[s], owners[min(e, len(owners) - 1)]
        return Match(True, score, hay[s:e + 1],
                     _bbox_for_words(page, first, last), (first, last), "fuzzy")

    # 3. a table row: the label and its figure share a line but are split
    #    by empty cells, so they are never adjacent in the text stream
    row = _row_match(page, needle)
    if row.found:
        return row

    # 4. last resort: anchor on the first and last few words of the quote
    anchored = _anchor_match(hay, owners, needle, page)
    if anchored.found:
        return anchored

    return Match(False, best[2] if best else 0.0, method="not_on_page")


def _best_window(hay: str, needle: str) -> tuple[int, int, float] | None:
    """Best-scoring window of roughly the needle's length."""
    n = len(needle)
    if n > len(hay):
        return (0, len(hay) - 1, fuzz.ratio(needle, hay))
    step = max(1, n // 6)
    best: tuple[int, int, float] | None = None
    for start in range(0, len(hay) - n + 1, step):
        window = hay[start:start + n]
        score = fuzz.ratio(needle, window)
        if best is None or score > best[2]:
            best = (start, start + n - 1, score)
        if score > 99:
            break
    if best is None:
        return None
    # refine around the winner
    s0 = max(0, best[0] - step)
    s1 = min(len(hay) - n, best[0] + step)
    for start in range(s0, s1 + 1):
        score = fuzz.ratio(needle, hay[start:start + n])
        if score > best[2]:
            best = (start, start + n - 1, score)
    return best


#: Words whose vertical centres fall within this many points are one row.
ROW_TOLERANCE = 3.0


def _rows(page: Page) -> list[list]:
    """Group a page's words into visual rows by their vertical centre."""
    ordered = sorted(page.words, key=lambda w: ((w.y0 + w.y1) / 2, w.x0))
    rows: list[list] = []
    for w in ordered:
        centre = (w.y0 + w.y1) / 2
        if rows and abs(centre - rows[-1][0]) <= ROW_TOLERANCE:
            rows[-1][1].append(w)
        else:
            rows.append([centre, [w]])
    return [sorted(r[1], key=lambda w: w.x0) for r in rows]


def _row_match(page: Page, needle: str) -> Match:
    """Match a quote against one visual row of a table.

    A row quoted as "Profit for the year 508.80" sits in the PDF as a label
    and a figure with several empty columns between them. Requiring the words
    to be adjacent would reject a true quote; requiring them to share a row,
    in order, does not.
    """
    tokens = needle.split()
    if len(tokens) < 2:
        return Match(False, 0.0, method="row_needs_two_tokens")

    best: Match = Match(False, 0.0, method="no_row")
    for row in _rows(page):
        cells = [normalise_text(w.text) for w in row]
        stream = " ".join(c for c in cells if c)
        if not stream:
            continue
        # every token of the quote must appear in this row, in order
        pos, matched_idx = 0, []
        for tok in tokens:
            for j in range(pos, len(cells)):
                if cells[j] == tok or (len(tok) > 3 and tok in cells[j]):
                    matched_idx.append(j)
                    pos = j + 1
                    break
            else:
                matched_idx = []
                break
        if not matched_idx:
            continue
        first = row[matched_idx[0]].idx
        last = row[matched_idx[-1]].idx
        score = max(MIN_SCORE, fuzz.token_set_ratio(needle, stream))
        cand = Match(True, score, stream,
                     _bbox_for_words(page, min(first, last), max(first, last)),
                     (min(first, last), max(first, last)), "row")
        if score > best.score:
            best = cand
    return best


def _anchor_match(hay: str, owners: list[int], needle: str, page: Page) -> Match:
    """Match on the quote's opening and closing words.

    A table cell quoted as one sentence often has whitespace and stray
    characters between its parts in the PDF. The ends still pin it down.
    """
    parts = needle.split()
    if len(parts) < 6:
        return Match(False, 0.0, method="too_few_words_to_anchor")
    head, tail = " ".join(parts[:4]), " ".join(parts[-4:])
    i = hay.find(head)
    if i < 0:
        return Match(False, 0.0, method="head_not_found")
    j = hay.find(tail, i + len(head))
    if j < 0 or (j - i) > len(needle) * 3:
        return Match(False, 0.0, method="tail_not_found")
    end = j + len(tail) - 1
    first, last = owners[i], owners[min(end, len(owners) - 1)]
    span = hay[i:end + 1]
    score = max(0.0, 100.0 - 100.0 * Levenshtein.distance(needle, span) / max(len(needle), 1))
    return Match(True, max(score, MIN_SCORE), span,
                 _bbox_for_words(page, first, last), (first, last), "anchored")


_NUM = re.compile(r"-?\d[\d,]*\.?\d*")


def numbers_in(text: str) -> list[str]:
    """Every number written in `text`, digit grouping removed.

    A figure in brackets is reported twice, once as written and once
    negated. Accounting tables print a loss as "(177.37)" and the extraction
    contract tells the reader to report that as -177.37 -- so a check that
    read only the positive form rejected the very answer it asked for. The
    bracket is not always a minus sign, though: "(21)" may be a note marker
    or a cross-reference. Offering both readings keeps the check from
    asserting a sign the page has not settled, while letting the convention
    through where it is meant.
    """
    out: list[str] = []
    for m in _NUM.finditer(text or ""):
        token = m.group(0).replace(",", "")
        out.append(token)
        start, end = m.span()
        before = (text[start - 1] if start else "")
        after = (text[end] if end < len(text) else "")
        if before == "(" and after == ")" and not token.startswith("-"):
            out.append(f"-{token}")
    return out


def number_present(haystack: str, value: float | str, tolerance: float = 0.0) -> bool:
    """Is `value` one of the numbers written in `haystack`?

    Compared as text first so 508.80 matches "508.80", then numerically so
    5,72,82,100 matches 57282100 and 78.83 matches 78.830.
    """
    if value is None:
        return False
    target = str(value).replace(",", "").rstrip("0").rstrip(".")
    found = numbers_in(haystack)
    for f in found:
        if f.rstrip("0").rstrip(".") == target:
            return True
    try:
        v = float(str(value).replace(",", ""))
    except ValueError:
        return False
    for f in found:
        try:
            g = float(f)
        except ValueError:
            continue
        if g == v or (tolerance and abs(g - v) <= abs(v) * tolerance):
            return True
    return False
