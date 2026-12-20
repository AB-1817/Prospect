"""A page as a reader sees it: rows across, cells apart.

A PDF stores a table as a loose run of numbers. Read in that order, nothing
says which year a figure belongs to. This puts each printed line back on one
line and marks the gaps between cells, so the headings sit over their figures.
It is what the model is shown; the gate works from the positions themselves.

One printed line is not always one row. A column heading in a prospectus is
routinely set over two or three lines -- "For the period" / "ended June 30," /
"2026" -- and each of those lines, taken on its own, has its own idea of where
the cells begin. The fragments then land in the wrong columns: the stub
period's year ends up orphaned on a line of its own while the full year's
"2026" sits directly above the stub's figures. A reader matching cells to
headings by position is then reading a true table and reaching a false
conclusion. The stitching below puts every fragment of a heading back over the
column it was printed above, so that the heading row has one cell per column.
"""

from __future__ import annotations

import re

from backend.services.parser.pdf_parser import Page

#: A gap wider than this many average characters separates two cells.
CELL_GAP = 2.2
#: A newspaper page has unrelated columns side by side; joining them misleads.
MAX_WIDTH = 900
#: Two right edges within this many points belong to the same column. Figures
#: in a column are right-aligned, so the right edge identifies the column far
#: more reliably than the left edge or the centre.
COLUMN_TOLERANCE = 7.0
#: A heading fragment is taken to sit over a column when its right edge is
#: within this fraction of the column spacing. Beyond that it belongs to the
#: row-label column instead.
NEAR = 0.6
#: Headings set over more than this many lines are not stitched: the block is
#: more likely to be prose than a heading. A two-level heading -- period
#: groups over "Amount" and "As a percentage of revenue" sub-columns -- runs
#: to eight printed lines in this prospectus.
MAX_HEADER_LINES = 12

#: A figure, as opposed to a bare year. A column heading is "2026"; a cell
#: under it is "3,626.48" or "(177.37)" or "4.41%". Requiring a separator,
#: a bracket or a sign keeps the heading row from being read as data, which
#: is what decides where the heading block ends and the table begins.
_FIGURE = re.compile(r"^[(\-\u2212]?\s*\d[\d,]*(?:\.\d+)?\s*\)?%?$")


def _is_figure(text: str) -> bool:
    t = text.strip()
    if not _FIGURE.match(t):
        return False
    return any(ch in t for ch in ".,()%\u2212") or t.startswith("-")


def _lines(words: list) -> list[list]:
    """Group words into printed lines by their vertical centre."""
    words = sorted(words, key=lambda w: ((w.y0 + w.y1) / 2, w.x0))
    out: list[list] = []
    middle = None
    for w in words:
        y = (w.y0 + w.y1) / 2
        if middle is None or abs(y - middle) > max(2.0, (w.y1 - w.y0) * 0.35):
            out.append([])
            middle = y
        out[-1].append(w)
    return out


def _cells(line: list) -> list[list]:
    """Split one printed line into cells on the wide gaps between words."""
    line = sorted(line, key=lambda w: w.x0)
    size = sum(w.x1 - w.x0 for w in line) / max(1, sum(len(w.text) for w in line))
    cells, current = [], [line[0]]
    for a, b in zip(line, line[1:]):
        if b.x0 - a.x1 > CELL_GAP * size:
            cells.append(current)
            current = []
        current.append(b)
    cells.append(current)
    return cells


def _text(cell: list) -> str:
    return " ".join(w.text for w in cell)


def _columns(lines: list[list]) -> tuple[list[float], int, float]:
    """The figure columns of a table: their right edges, and where data starts.

    Returns the column right edges, the index of the first line that is a data
    row, and the left margin of the row labels. A table is recognised by its
    data, not by its heading, because the heading is the thing in doubt.
    """
    first, edges, label = -1, [], None
    for i, line in enumerate(lines):
        cells = _cells(line)
        figures = [c for c in cells if _is_figure(_text(c))]
        if len(figures) < 2:
            continue
        if first < 0:
            first = i
        for cell in figures:
            edges.append(cell[-1].x1)
        head = cells[0]
        if not _is_figure(_text(head)):
            # The row label. Its left edge is the margin every label on this
            # table shares, and it is what marks the start of the heading.
            label = head[0].x0 if label is None else min(label, head[0].x0)
    if first < 0 or not edges:
        return [], -1, 0.0
    clustered: list[list[float]] = []
    for edge in sorted(edges):
        if clustered and edge - clustered[-1][-1] <= COLUMN_TOLERANCE:
            clustered[-1].append(edge)
        else:
            clustered.append([edge])
    # A column has to appear on more than one row to be a column at all;
    # a single stray figure in the margin is not one.
    kept = [sum(c) / len(c) for c in clustered if len(c) > 1] or \
           [sum(c) / len(c) for c in clustered]
    return kept, first, (label if label is not None else 0.0)


def _header_block(lines: list[list], edges: list[float], first_data: int,
                  label_x0: float) -> int:
    """Where the heading block starts, found by walking up from the data.

    A line belongs to the heading while it still has a cell standing over one
    of the columns. The walk stops on the line that also carries the row-label
    word -- "Particulars" -- because that is the top of the heading. Prose
    above a table does not stand over the columns, so the walk stops short of
    it rather than folding a sentence into the heading row.
    """
    spacing = (min(b - a for a, b in zip(edges, edges[1:]))
               if len(edges) > 1 else 48.0)
    start = -1
    for i in range(first_data - 1, max(-1, first_data - MAX_HEADER_LINES - 1), -1):
        cells = _cells(lines[i])
        over = any(any(abs(c[-1].x1 - e) <= spacing * NEAR for e in edges)
                   or any(c[0].x0 <= e <= c[-1].x1 for e in edges)
                   for c in cells)
        if not over:
            break
        start = i
        if any(abs(w.x0 - label_x0) <= COLUMN_TOLERANCE for w in lines[i]):
            break
    return start


def _stitch(lines: list[list], edges: list[float], start: int,
            first_data: int, label_x0: float) -> str:
    """Fold a multi-line heading into one row, a cell over each column."""
    spacing = (min(b - a for a, b in zip(edges, edges[1:]))
               if len(edges) > 1 else 48.0)
    label: list[str] = []
    columns: list[list[str]] = [[] for _ in edges]
    for i in range(start, first_data):
        for cell in _cells(lines[i]):
            text, x0, x1 = _text(cell), cell[0].x0, cell[-1].x1
            # Which columns does this fragment stand over? A column occupies
            # the strip between the previous column's right edge and its own,
            # so a group heading centred over two sub-columns overlaps both
            # strips even though it contains neither right edge.
            covered = []
            for j, e in enumerate(edges):
                left = edges[j - 1] if j else label_x0
                if x0 < e and x1 > left:
                    covered.append(j)
            if len(covered) > 1:
                # A heading printed across several columns, such as "For the
                # year ended March 31," over 2026, 2025 and 2024. It belongs
                # to each of them, not to the first.
                for j in covered:
                    columns[j].append(text)
                continue
            near = [(abs(x1 - e), j) for j, e in enumerate(edges)
                    if abs(x1 - e) <= spacing * NEAR]
            if near:
                columns[min(near)[1]].append(text)
            elif abs(x0 - label_x0) <= spacing:
                label.append(text)
    if not any(columns):
        return ""
    return " | ".join([" ".join(label)] + [" ".join(c) for c in columns])


def as_rows(page: Page) -> str:
    words = [w for w in page.words if w.text.strip()]
    if not words or max(w.x1 for w in words) > MAX_WIDTH:
        return page.text
    lines = _lines(words)
    edges, first_data, label_x0 = _columns(lines)
    stitched, start = "", -1
    if edges and first_data > 0:
        start = _header_block(lines, edges, first_data, label_x0)
        if start >= 0:
            stitched = _stitch(lines, edges, start, first_data, label_x0)
    out = []
    for i, line in enumerate(lines):
        if stitched and start <= i < first_data:
            if i == start:
                out.append(stitched)
            continue
        out.append(" | ".join(_text(c) for c in _cells(line)))
    return "\n".join(out)
