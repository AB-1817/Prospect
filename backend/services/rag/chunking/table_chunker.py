"""Chunk a financial table without separating a figure from its headings.

This is the rule the rest of Prospect is built around, restated for
retrieval: a number means nothing without the row it sits in, the column
above it, the period that column names and the scale the table is printed in.
`cellproof.py` enforces that for extraction. The same rule has to hold here,
because a retrieved row that has lost its header is exactly the evidence that
produces a confident wrong answer.

So a table page is cut into row groups, and **every group repeats the table's
caption and its header lines**. A group is therefore readable alone, which
costs some duplication in the index and buys a citation that can be checked.

A parent chunk holds the whole table, so a question about the shape of a
statement retrieves the statement rather than one band of rows.
"""

from __future__ import annotations

import re

from backend.services.rag.config import ChunkingConfig
from backend.services.rag.document_adapter import DocumentView
from backend.services.rag.normalization import Chunk

#: A line naming a period, a scale or a basis. These are the lines that must
#: travel with every row group: lose them and the figures below are unmoored.
_HEADERish = re.compile(
    r"(?i)(fy\s?20\d\d|20\d\d-\d\d|as at|as on|year ended|period ended|"
    r"quarter|three months|six months|nine months|particulars|"
    r"restated|consolidated|standalone|audited|unaudited|"
    r"in (?:rs|inr|\u20b9)|rs\.? in|\u20b9 in|lakh|crore|million|billion|%)")

_FIGURES = re.compile(r"\(?-?\d[\d,]*(?:\.\d+)?\)?")


def _split_header(lines: list[str]) -> tuple[list[str], list[str]]:
    """Where the headings stop and the data begins.

    A heading line names a period, a basis or a scale and carries few
    figures. The first line that is mostly figures starts the body. Scanning
    only the top of the page keeps a mid-table subtotal from being mistaken
    for a second header.
    """
    header: list[str] = []
    for i, line in enumerate(lines[:12]):
        figures = len(_FIGURES.findall(line))
        if _HEADERish.search(line) or figures <= 1:
            header.append(line)
            continue
        return header, lines[i:]
    return header, lines[len(header):]


def _row_label(line: str) -> str:
    """The words before the first figure: what the row is called."""
    match = _FIGURES.search(line)
    label = line[:match.start()] if match else line
    return re.sub(r"\s+", " ", label).strip(" |:\t")


def chunk_table_page(view: DocumentView, page, cfg: ChunkingConfig,
                     case_id: str) -> list[Chunk]:
    section = view.section_for(page.pdf_page)
    title = section.title if section else ""
    lines = [ln.rstrip() for ln in (page.text or "").splitlines() if ln.strip()]
    if not lines:
        return []

    header, body = _split_header(lines)
    header_text = "\n".join(header).strip()
    table_id = f"{view.checksum[:12]}-t{page.pdf_page}"
    stamp = f"[{title}]\n" if title else ""

    # The parent: the whole table, for a question about the statement itself.
    parent = Chunk(
        chunk_id=f"{table_id}-all",
        case_id=case_id,
        document_id=view.document_id,
        doc_id=view.doc_id,
        file_name=view.file_name,
        doc_type=view.doc_type,
        confidentiality=view.confidentiality.value,
        checksum=view.checksum,
        text=stamp + "\n".join(lines),
        pdf_page=page.pdf_page,
        printed_page=page.printed_page,
        kind="table",
        section_title=title,
        section_path=title,
        table_id=table_id,
        version_label=view.version_label,
        published_on=view.published_on,
        is_scanned=view.is_scanned,
        chunking_version=cfg.version,
    )
    out = [parent]

    if not body:
        return out

    for start in range(0, len(body), cfg.table_rows_per_chunk):
        rows = body[start:start + cfg.table_rows_per_chunk]
        if not rows:
            continue
        # Every group carries the caption and the headings. This repetition
        # is the point of the file.
        text = stamp
        if header_text:
            text += header_text + "\n"
        text += "\n".join(rows)
        out.append(Chunk(
            chunk_id=f"{table_id}-r{start}",
            case_id=case_id,
            document_id=view.document_id,
            doc_id=view.doc_id,
            file_name=view.file_name,
            doc_type=view.doc_type,
            confidentiality=view.confidentiality.value,
            checksum=view.checksum,
            text=text,
            pdf_page=page.pdf_page,
            printed_page=page.printed_page,
            kind="table",
            section_title=title,
            section_path=title,
            parent_id=parent.chunk_id,
            table_id=table_id,
            row_label=_row_label(rows[0]),
            version_label=view.version_label,
            published_on=view.published_on,
            is_scanned=view.is_scanned,
            chunking_version=cfg.version,
        ))
    return out
