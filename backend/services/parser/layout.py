"""A page as a reader sees it: rows across, cells apart.

A PDF stores a table as a loose run of numbers. Read in that order, nothing
says which year a figure belongs to. This puts each printed line back on one
line and marks the gaps between cells, so the headings sit over their figures.
It is what the model is shown; the gate works from the positions themselves.
"""

from __future__ import annotations

from backend.services.parser.pdf_parser import Page

#: A gap wider than this many average characters separates two cells.
CELL_GAP = 2.2
#: A newspaper page has unrelated columns side by side; joining them misleads.
MAX_WIDTH = 900


def as_rows(page: Page) -> str:
    words = [w for w in page.words if w.text.strip()]
    if not words or max(w.x1 for w in words) > MAX_WIDTH:
        return page.text
    words.sort(key=lambda w: ((w.y0 + w.y1) / 2, w.x0))
    lines: list[list] = []
    middle = None
    for w in words:
        y = (w.y0 + w.y1) / 2
        if middle is None or abs(y - middle) > max(2.0, (w.y1 - w.y0) * 0.35):
            lines.append([])
            middle = y
        lines[-1].append(w)
    out = []
    for line in lines:
        line.sort(key=lambda w: w.x0)
        size = sum(w.x1 - w.x0 for w in line) / max(1, sum(len(w.text) for w in line))
        text = line[0].text
        for a, b in zip(line, line[1:]):
            text += (" | " if b.x0 - a.x1 > CELL_GAP * size else " ") + b.text
        out.append(text)
    return "\n".join(out)
