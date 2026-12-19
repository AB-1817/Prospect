"""Prove which cell of a financial table a figure was read from.

Finding a number on the cited page, even in the right row, does not say which
year it belongs to: a restated row prints four periods side by side. This
module works from the word coordinates of the page. It finds the figure, the
label of its row and the heading of its column, and states the period, the
accounting basis and the unit that the page itself gives that cell.

It fails closed. A cell whose period cannot be established is "unproven", and
the gate refuses it exactly as it refuses a cell proved to be another year's.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import combinations

from backend.services.engine.units import _scale, sniff_unit
from backend.services.parser.locator import Match, _bbox_for_words, _rows, numbers_in
from backend.services.parser.pdf_parser import Page, Word, normalise_text

MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
     "nov", "dec"), 1)}
_MONTH_WORD = re.compile(
    r"^\(?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?$", re.I)
_DMY = re.compile(r"^(\d{1,2})[-/.]([A-Za-z]{3})[-/.](\d{2}|\d{4})[*#^]*$")
_YEAR = re.compile(r"^\(?(20\d\d)[*#^,.):]*$")
_FY_TOKEN = re.compile(r"^FY\s?'?(\d{2}|\d{4})[*#^]*$", re.I)

#: A row that heads columns is made of these words and dates, and no others.
#: Prose that happens to name two years is therefore never read as a heading.
_HEADER_VOCAB = {
    "particulars", "particulars*", "as", "at", "on", "of", "for", "the", "and",
    "year", "years", "ended", "ending", "period", "three", "six", "nine",
    "months", "month", "quarter", "half", "fiscal", "fiscals", "financial",
    "note", "notes", "no.", "no", "consolidated", "standalone", "restated",
    "audited", "unaudited", "", "-",
}

#: How far from a column's heading a figure may sit, in points.
MAX_COLUMN_OFFSET = 48.0
#: Two headings this nearly equidistant from a figure leave it unresolved.
MIN_MARGIN = 6.0
#: Words of one heading are at most this far apart.
MAX_WORD_SPACE = 9.0


@dataclass
class CellProof:
    """What the page says about the cell a figure sits in."""

    status: str                       # proven | mismatch | unproven
    reason: str
    failed: str = ""                  # cell_period | cell_row | cell_column | cell_unit | cell_unproven
    period: str | None = None
    basis: str | None = None
    row_label: str = ""
    column_label: str = ""
    unit: str | None = None
    method: str = ""                  # column heading | row heading | sentence
    cell_bbox: dict | None = None
    row_numbers: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "proven"

    def to_dict(self) -> dict:
        return {
            "status": self.status, "reason": self.reason, "failed": self.failed,
            "period": self.period, "basis": self.basis,
            "row_label": self.row_label, "column_label": self.column_label,
            "unit": self.unit, "method": self.method,
            "cell_bbox": self.cell_bbox, "row_numbers": self.row_numbers,
        }


@dataclass
class _Column:
    x: float
    period: str
    label: str
    basis: str | None = None


def period_code(month: int | None, year: int, duration: str = "") -> str:
    """An Indian fiscal period. March closes the year; June opens the next."""
    if month in (None, 3):
        return f"FY{year}"
    fiscal = year + 1 if month > 3 else year
    quarter = {6: "Q1", 9: "Q2", 12: "Q3"}.get(month)
    if quarter is None:
        return f"M{month:02d}-{year}"
    if duration == "half" and month == 9:
        return f"H1FY{fiscal}"
    if duration == "nine" and month == 12:
        return f"9MFY{fiscal}"
    return f"{quarter}FY{fiscal}"


def period_key(period: str | None) -> str:
    return "".join(c for c in (period or "").upper() if c.isalnum())


def prove(page: Page, spec, value: str, match: Match) -> CellProof:
    """Establish the row, column, period, basis and unit of one figure."""
    target = _num(value)
    if target is None:
        return _unproven(f"{value!r} is not a number")

    rows = _rows(page)
    found = _cells(rows, match, target)
    if not found:
        return _unproven("the figure could not be located as a cell on the page")

    # The same figure may be printed twice in the matched text. One proven
    # cell is enough; otherwise the most informative failure is reported.
    proofs = [_prove_cell(page, rows, r, w, spec, target) for r, w in found]
    proofs.sort(key=lambda p: {"proven": 0, "mismatch": 1, "unproven": 2}[p.status])
    return proofs[0]


def misnamed(page: Page, spec, value: str, match: Match) -> str | None:
    """Why this figure is not the one named, for a field with no period.

    A share count or a percentage has no year to prove, but it still has a
    subject. "Total (A) 17.43" under Promoters is not the holding of the
    promoters and promoter group, however well the page supports the number.
    """
    target = _num(value)
    if target is None or not (spec.row_terms or spec.row_excludes):
        return None
    rows, why = _rows(page), None
    for index, cell in _cells(rows, match, target):
        own, label = _row_label(rows, index, cell)
        text = f"{label} {_wrapped_below(rows, index, cell)} {match.matched_text}"
        words = [w for w in rows[index] if re.fullmatch(r"[A-Za-z]{2,}[,.]?", w.text)]
        if _is_prose(rows[index], cell) or len(words) >= 5:
            text += " " + _sentence(page, cell)
        why = _line_item(spec, own, text, _caption(rows, index))
        if why is None:
            return None
    return why or "the figure could not be located as a cell on the page"


# ----------------------------------------------------------------- one cell

def _prove_cell(page: Page, rows: list[list[Word]], index: int, cell: Word,
                spec, target: float) -> CellProof:
    row = rows[index]
    own_label, label = _row_label(rows, index, cell)
    out = CellProof("unproven", "", row_label=label,
                    cell_bbox=_bbox_for_words(page, cell.idx, cell.idx),
                    row_numbers=[w.text for w in row if _is_number(w)])

    if _is_prose(row, cell):
        out.method = "sentence"
        periods = _sentence_periods(page, cell)
        if len(periods) == 1:
            out.period = next(iter(periods))
        out.column_label = ", ".join(sorted(periods))
        text = own_label = _sentence(page, cell)
    else:
        dated = _periods_in(" ".join(w.text for w in row if w.x1 <= cell.x0))
        heading = _phrase_above(rows, index, cell)
        if len(dated) == 1:
            out.method, out.period = "row heading", next(iter(dated))
            own_label = f"{own_label} {heading}"
            out.column_label = heading
        else:
            out.method = "column heading"
            column, why, columns = _column_of(rows, index, cell)
            if column is None:
                out.reason = why
                out.failed = "cell_unproven"
            else:
                out.period, out.basis = column.period, column.basis
                out.column_label = column.label
                clash = _sub_column(rows, index, cell, column, columns, spec)
                if clash:
                    out.status, out.failed, out.reason = "mismatch", "cell_column", clash
                    return out
        text = f"{label} {heading}"

    out.basis = out.basis or _page_basis(page)

    # 1. the row is the line item that was asked for
    bad = _line_item(spec, own_label, text, _caption(rows, index))
    if bad:
        out.status, out.failed, out.reason = "mismatch", "cell_row", bad
        return out

    # 2. the column is the period that was asked for
    if out.period is None:
        out.failed = "cell_unproven"
        out.reason = out.reason or (
            "the page does not settle which period this figure belongs to")
        return out
    if period_key(out.period) != period_key(spec.period):
        out.status, out.failed = "mismatch", "cell_period"
        out.reason = (f"{cell.text} is the {out.period} figure "
                      f"(column \"{out.column_label or out.period}\"), "
                      f"but {spec.period} was asked for")
        return out

    # 3. a figure in brackets is a negative figure, and only that
    printed_negative = bool(re.search(r"\(\s*[\d,.]+\s*\)", cell.text)
                            or cell.text.startswith("-"))
    if (target < 0) != printed_negative:
        out.status, out.failed = "mismatch", "cell_sign"
        out.reason = (f"the page prints {cell.text}, a "
                      f"{'negative' if printed_negative else 'positive'} figure, "
                      f"but it was reported as {target:g}")
        return out

    # 4. the scale stated nearest above the table is the declared one
    out.unit = _nearest_unit(rows, index)
    want, have = _scale(spec.unit), _scale(out.unit)
    if want is not None and have is None:
        out.unit = None

    out.status = "proven"
    out.reason = (f"{cell.text} sits in the row \"{label[:80]}\" and the "
                  f"{out.period} column"
                  + (f", {out.basis}" if out.basis else ""))
    return out


def _unproven(reason: str) -> CellProof:
    return CellProof("unproven", reason, failed="cell_unproven")


# ----------------------------------------------------------- finding the cell

def _num(text: str | None) -> float | None:
    t = (text or "").replace(",", "").replace("\u20b9", "").strip()
    t = re.sub(r"^\((.*)\)$", r"-\1", t).rstrip("*#^%")
    try:
        return float(t)
    except ValueError:
        return None


def _is_number(w: Word) -> bool:
    """A figure in a table cell, as opposed to a year or a footnote mark."""
    t = w.text.strip("*#^%$\u20b9")
    if not re.fullmatch(r"\(?-?[\d,]+(?:\.\d+)?\)?", t) or not re.search(r"\d", t):
        return t in {"-", "\u2013"}
    return not _YEAR.match(w.text)


def _holds(w: Word, target: float) -> bool:
    for n in numbers_in(w.text):
        try:
            if abs(float(n)) == abs(target):
                return True
        except ValueError:
            continue
    return False


def _cells(rows, match: Match, target: float) -> list[tuple[int, Word]]:
    lo, hi = match.word_span or (0, 10**9)
    inside, same_row = [], []
    for i, row in enumerate(rows):
        touches = any(lo <= w.idx <= hi for w in row)
        for w in row:
            if not _holds(w, target):
                continue
            if lo <= w.idx <= hi:
                inside.append((i, w))
            elif touches:
                same_row.append((i, w))
    return inside or same_row


def _is_prose(row: list[Word], cell: Word) -> bool:
    after = [w for w in row if w.x0 >= cell.x1
             and re.fullmatch(r"[A-Za-z][A-Za-z,.'\u2019-]+", w.text)]
    return len(after) >= 2


# -------------------------------------------------------------- the row label

def _label_words(row: list[Word], limit: float) -> list[Word]:
    """The words before a row's first figure. "Top 5" keeps its 5."""
    out: list[Word] = []
    for w in row:
        if w.x0 >= limit:
            break
        if _is_number(w):
            plain = re.fullmatch(r"\d{1,2}", w.text)
            if not (plain and out):
                break
        out.append(w)
    return out


def _row_label(rows, index: int, cell: Word) -> tuple[str, str]:
    """(the row's own label, the label with any line wrapped above or below)."""
    def text(row):
        return " ".join(w.text for w in _label_words(row, cell.x0))

    here, own = _y(rows[index]), text(rows[index])
    parts = [own]
    for step in (-1, 1):
        j = index + step
        while 0 <= j < len(rows) and abs(_y(rows[j]) - here) <= 13:
            if any(_is_number(w) and re.search(r"[.,(]", w.text)
                   for w in rows[j]):
                break
            parts = [text(rows[j])] + parts if step < 0 else parts + [text(rows[j])]
            j += step
    return own, " ".join(p for p in parts if p).strip()


def _wrapped_below(rows, index: int, cell: Word) -> str:
    """A label set in a narrow column: "Promoters / and / Promoter / Group"."""
    words = _label_words(rows[index], cell.x0)
    out = [" ".join(w.text for w in words)]
    for j in range(index + 1, min(index + 6, len(rows))):
        if _y(rows[j]) - _y(rows[j - 1]) > 13 or any(
                _is_number(w) and re.search(r"[.,(]", w.text) for w in rows[j]):
            break
        out.append(" ".join(w.text for w in _label_words(rows[j], cell.x0)))
    return " ".join(re.sub(r"\s\d+$", "", o) for o in out if o)


def _fold(text: str) -> str:
    return " ".join(normalise_text(text).replace("/", " ").split())


#: A row label that states no line item of its own: a total, a subtotal, or
#: a date. What such a row holds is named by the table it sits in.
_SUMMARY = re.compile(
    r"^\(?[A-Za-z]?\)?\s*(grand\s+)?totals?\b"
    r"|^(as\s+(on|of|at)\b|for\s+the\s+(year|period|quarter)\b)"
    r"|^\(?\d{1,2}[-/][A-Za-z]{3}[-/]\d{2,4}\)?$"
    r"|^\(?(19|20)\d\d\)?$", re.I)


def _is_summary_label(own: str) -> bool:
    return bool(_SUMMARY.match(_fold(own).strip()))


def _caption(rows, index: int, limit: int = 10) -> str:
    """The sentence introducing the table this row sits in.

    A prospectus often names the line item once, above the table, and labels
    the rows by date: "Reconciliation of Net Worth to Net Asset Value per
    Equity Share", and under it rows reading "As on March 31, 2026". The row
    does say what the figure is; it does it one line further up.
    """
    out: list[str] = []
    for j in range(index - 1, max(-1, index - limit), -1):
        row = rows[j]
        if sum(1 for w in row if _is_number(w)) >= 2:
            continue                        # another data row; keep looking
        if _is_header_row(row):
            continue                        # the column headings
        line = " ".join(w.text for w in row).strip()
        letters = sum(c.isalpha() for c in line)
        if letters < 8:
            continue
        out.append(line)
        if len(out) >= 2 or letters > 30:
            break
    return " ".join(reversed(out))


def _line_item(spec, own: str, text: str, caption: str = "") -> str | None:
    """Why this row is not the line item asked for, or None if it is."""
    stream = _fold(text)
    for phrase in getattr(spec, "row_excludes", ()) or ():
        if _fold(phrase) in _fold(own or text):
            return (f"the figure is in the row \"{text.strip()[:90]}\", which is "
                    f"not {spec.label} (it reads \"{phrase}\")")
    wanted = getattr(spec, "row_terms", ()) or ()
    if not wanted or any(_fold(p) in stream for p in wanted):
        return None
    # A total or a date names nothing by itself, so the table's caption may
    # name it. Only for such a row: an ordinary row in a well-captioned
    # table still has to say what it holds.
    if caption and _is_summary_label(own) and any(
            _fold(p) in _fold(caption) for p in wanted):
        return None
    return (f"the figure is in the row \"{text.strip()[:90]}\", which does "
            f"not name {spec.label}")


# -------------------------------------------------------------- the column

def _y(row) -> float:
    return (row[0].y0 + row[0].y1) / 2


def _dates_on(row) -> list[tuple[Word, int | None, int]]:
    """Column dates printed on one row: (word, month or None, year)."""
    out = []
    for i, w in enumerate(row):
        m = _DMY.match(w.text)
        if m and m.group(2).lower() in MONTHS:
            y = int(m.group(3))
            out.append((w, MONTHS[m.group(2).lower()], y if y > 99 else 2000 + y))
            continue
        fy = _FY_TOKEN.match(w.text)
        if fy:
            y = int(fy.group(1))
            out.append((w, 3, y if y > 99 else 2000 + y))
            continue
        m = _YEAR.match(w.text)
        if m:
            month = None
            for prev in _phrase_before(row, i):             # "June 30, 2026"
                mm = _MONTH_WORD.match(prev.text)
                if mm:
                    month = MONTHS[mm.group(1).lower()[:3]]
                    break
            out.append((w, month, int(m.group(1))))
    return out


def _phrase_before(row, i: int) -> list[Word]:
    """The one or two words printed against word `i`, with only a space between.

    "ended June 30,   2026" may be two headings that happen to share a line:
    the end of one column's date and the bare year of the next.
    """
    out: list[Word] = []
    for k in range(i - 1, max(-1, i - 3), -1):
        if row[k + 1].x0 - row[k].x1 > MAX_WORD_SPACE:
            break
        out.append(row[k])
    return out


def _is_header_row(row) -> bool:
    for w in row:
        t = normalise_text(w.text)
        if (t in _HEADER_VOCAB or _YEAR.match(w.text) or _DMY.match(w.text)
                or _MONTH_WORD.match(w.text) or _FY_TOKEN.match(w.text)
                or re.fullmatch(r"\(?\d{1,2}(st|nd|rd|th)?,?\)?", w.text)):
            continue
        return False
    return True


def _header_band(rows, index: int):
    """The nearest rows above that date at least two columns between them."""
    for j in range(index - 1, -1, -1):
        if not (_is_header_row(rows[j]) and _dates_on(rows[j])):
            continue
        band = [k for k in range(j, -1, -1)
                if _y(rows[j]) - _y(rows[k]) <= 16 and _is_header_row(rows[k])]
        dates = [(k, *d) for k in band for d in _dates_on(rows[k])]
        if len(dates) >= 2:
            return band, dates
    return None, None


def _column_of(rows, index: int, cell: Word) -> tuple[_Column | None, str, list[_Column]]:
    columns, why = _columns_above(rows, index)
    if not columns:
        return None, why, []
    seen = [c.period for c in columns]
    x = (cell.x0 + cell.x1) / 2
    order = sorted(columns, key=lambda c: abs(c.x - x))
    best = order[0]
    if abs(best.x - x) > MAX_COLUMN_OFFSET:
        return None, (f"{cell.text} does not sit under any dated column "
                      f"heading"), []
    if len(order) > 1 and abs(order[1].x - x) - abs(best.x - x) < MIN_MARGIN:
        return None, (f"{cell.text} sits between the {best.period} and "
                      f"{order[1].period} columns"), []
    if seen.count(best.period) > 1:
        return None, (f"two columns read as {best.period}, so the heading does "
                      f"not settle which one this figure is in"), []
    return best, "", columns


def columns_on(page: Page) -> list[_Column]:
    """The dated columns of the first table on a page, left to right.

    The gate works this out to place a figure. Telling the reader the same
    thing, from the same headings, is how the prompt and the gate come to
    agree about which column is which: the reader is no longer guessing at a
    heading split over three lines.
    """
    rows = _rows(page)
    for index in range(len(rows)):
        columns, _ = _columns_above(rows, index)
        if len(columns) >= 2:
            return sorted(columns, key=lambda c: c.x)
    return []


def _columns_above(rows, index: int) -> tuple[list[_Column], str]:
    """Every dated column heading governing the row at `index`."""
    band, dates = _header_band(rows, index)
    if not dates:
        return [], "no dated column headings were found above this row"

    dates.sort(key=lambda d: d[1].x0)
    words = [w for _, w, _, _ in dates]
    centres = [(w.x0 + w.x1) / 2 for w in words]
    months = [m for _, _, m, _ in dates]
    spans = [[w] for w in words]

    # A month printed on the line above its year belongs to the nearest year
    # that has none of its own.
    top = min(_y(rows[k]) for k in band)
    for row in rows[:index]:
        if not (-2 <= _y(rows[band[0]]) - _y(row) <= _y(rows[band[0]]) - top + 14):
            continue
        for w in row:
            mm = _MONTH_WORD.match(w.text)
            if not mm:
                continue
            same_line = any(w in _phrase_before(row, row.index(h))
                            for h in words if any(h is o for o in row))
            x = (w.x0 + w.x1) / 2
            i = min(range(len(centres)), key=lambda n: abs(centres[n] - x))
            if same_line or abs(centres[i] - x) > 45:
                continue
            if months[i] is None:
                months[i] = MONTHS[mm.group(1).lower()[:3]]
                spans[i].append(w)

    # "June 30, 2026" is three words; the heading's centre is the phrase's.
    for i, w in enumerate(words):
        for row in rows[:index]:
            if not any(other is w for other in row):
                continue
            for prev in _phrase_before(row, next(
                    n for n, o in enumerate(row) if o is w)):
                if (
                        _MONTH_WORD.match(prev.text)
                        or prev.text.lower().startswith("fiscal")
                        or re.fullmatch(r"\d{1,2},", prev.text)):
                    spans[i].append(prev)
    mids = [(min(w.x0 for w in s) + max(w.x1 for w in s)) / 2 for s in spans]

    above = [r for r in rows[:index]
             if 0 <= _y(rows[band[0]]) - _y(r) <= 62 and _sparse(r)]
    durations = _spread(above, mids, {
        "quarter": ("quarter",), "half": ("half",), "year": ("year",)})
    bases = _spread(above, mids, {
        "consolidated": ("consolidated",), "standalone": ("standalone",)})

    columns = [
        _Column(mids[i],
                period_code(months[i], dates[i][3],
                            (durations[i] if durations else "") or ""),
                " ".join(w.text for w in sorted(
                    spans[i], key=lambda w: (round(w.y0), w.x0))),
                bases[i] if bases else None)
        for i in range(len(dates))
    ]
    return columns, ""


def _sub_column(rows, index: int, cell: Word, column: _Column,
                columns: list[_Column], spec) -> str | None:
    """Where a year splits into an amount and a percentage, which one is this?"""
    x = (cell.x0 + cell.x1) / 2
    siblings = [w for w in rows[index] if _is_number(w) and w is not cell
                and re.search(r"\.", w.text)
                and min(columns, key=lambda c: abs(
                    c.x - (w.x0 + w.x1) / 2)) is column]
    if not siblings:
        return None
    under = []
    for row in reversed(rows[:index]):
        if _dates_on(row) and _is_header_row(row):
            break
        if any(_is_number(w) and "." in w.text for w in row):
            continue
        under += [w.text for w in row if abs((w.x0 + w.x1) / 2 - x) <= 25]
    text = " ".join(under).lower()
    percent = "percent" in text or "%" in text
    amount = "amount" in text or "million" in text or "lakh" in text
    if percent == amount:
        return (f"{cell.text} shares the {column.period} column with another "
                f"figure and the page does not settle which is which")
    if percent != (spec.unit == "PERCENT"):
        return (f"{cell.text} is in the {'percentage' if percent else 'amount'} "
                f"column, but {spec.label} is in {spec.unit}")
    return None


def _sparse(row) -> bool:
    """A grouping heading is a few words, not a sentence or a page title."""
    words = [normalise_text(w.text) for w in row]
    return all(w in _HEADER_VOCAB or re.fullmatch(r"[\d, ]+", w)
               or _MONTH_WORD.match(w) or not w for w in words)


def _spread(rows, mids: list[float], names: dict[str, tuple[str, ...]]):
    """Assign spanning headings ("Consolidated", "Half year") to columns.

    A spanning heading is centred over the columns it covers, so the right
    assignment is the split of the columns into consecutive groups whose
    centres lie closest to the headings.
    """
    for row in rows:
        labels = []
        for i, w in enumerate(row):
            t = normalise_text(w.text)
            for name, words in names.items():
                if t not in words:
                    continue
                if name == "year" and i and normalise_text(row[i - 1].text) == "half":
                    continue
                tail = [w] + [n for n in row[i + 1:i + 3]
                              if normalise_text(n.text) in ("year", "ended")
                              and n.x0 - w.x1 < 45]
                labels.append(((w.x0 + max(n.x1 for n in tail)) / 2, name))
        k, n = len(labels), len(mids)
        if k < 2 or k > n or len({name for _, name in labels}) < 2:
            continue
        labels.sort()
        best, choice = None, None
        for cuts in combinations(range(1, n), k - 1):
            edges = (0, *cuts, n)
            cost = sum(abs(sum(mids[a:b]) / (b - a) - labels[g][0])
                       for g, (a, b) in enumerate(zip(edges, edges[1:])))
            if best is None or cost < best:
                best, choice = cost, edges
        out = []
        for g, (a, b) in enumerate(zip(choice, choice[1:])):
            out += [labels[g][1]] * (b - a)
        return out
    return None


def _phrase_above(rows, index: int, cell: Word) -> str:
    """The column heading over a cell whose row carries its own date."""
    x = (cell.x0 + cell.x1) / 2
    for row in reversed(rows[:index]):
        if _y(rows[index]) - _y(row) > 130:
            break
        if any(_is_number(w) for w in row) or _is_header_row(row):
            continue
        phrases, current = [], [row[0]]
        for w in row[1:]:
            if w.x0 - current[-1].x1 > 14:
                phrases.append(current)
                current = []
            current.append(w)
        phrases.append(current)
        if len(phrases) < 2:
            continue
        near = min(phrases, key=lambda p: abs((p[0].x0 + p[-1].x1) / 2 - x))
        if abs((near[0].x0 + near[-1].x1) / 2 - x) <= 60:
            return " ".join(w.text for w in near)
    return ""


# ------------------------------------------------------------- periods in text

_PHRASE = re.compile(
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+(20\d\d)"
    r"|\bfiscals?\s+(20\d\d)|\bfy\s?(20\d\d)", re.I)


def _periods_in(text: str) -> set[str]:
    out = set()
    for m in _PHRASE.finditer(text):
        if m.group(1):
            out.add(period_code(MONTHS[m.group(1).lower()[:3]], int(m.group(2))))
        else:
            out.add(f"FY{m.group(3) or m.group(4)}")
    return out


def _sentence(page: Page, cell: Word) -> str:
    ordered = sorted(page.words, key=lambda w: w.idx)
    at = next(i for i, w in enumerate(ordered) if w.idx == cell.idx)

    def ends(w: Word) -> bool:
        return bool(re.search(r"[A-Za-z0-9)][.;]$", w.text)) and len(w.text) > 3

    lo = at
    while lo > 0 and at - lo < 60 and not ends(ordered[lo - 1]):
        lo -= 1
    hi = at
    while hi < len(ordered) - 1 and hi - at < 60 and not ends(ordered[hi]):
        hi += 1
    return " ".join(w.text for w in ordered[lo:hi + 1])


def _sentence_periods(page: Page, cell: Word) -> set[str]:
    return _periods_in(_sentence(page, cell))


# ------------------------------------------------------------ basis and unit

def _page_basis(page: Page) -> str | None:
    """The basis the page is headed with, where it names exactly one."""
    head = normalise_text(" ".join(page.text.split())[:700])
    both = [b for b in ("consolidated", "standalone") if b in head]
    if len(both) == 1:
        return both[0]
    # Elsewhere on the page only the name of the statements counts: prose uses
    # "standalone" for things that have nothing to do with accounting.
    body = normalise_text(page.text)
    both = [b for b in ("consolidated", "standalone")
            if f"{b} financial" in body]
    return both[0] if len(both) == 1 else None


def _nearest_unit(rows, index: int) -> str | None:
    """The money scale stated closest above the row."""
    for row in reversed(rows[:index + 1]):
        text = " ".join(w.text for w in row)
        if re.search(r"million|crore|lakh", text, re.I):
            unit = sniff_unit(text)
            if unit and _scale(unit) is not None:
                return unit
    return None
