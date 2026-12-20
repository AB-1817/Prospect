"""Read-only access to documents Prospect has already registered and parsed.

This package owns no parser, no storage and no document record. It reads what
`services/parser` produced and what `services/ingest` classified, and it
writes nothing back. If this file were deleted the appraisal pipeline would
not notice.

That is deliberate and it is the whole integration surface: one adapter, so
that "RAG changed how a document is read" can never be true. A page's text,
its printed page number, its section map and its classification all come from
the same functions the verification gate uses, which is also why a citation
produced here lands on the same page a reviewer sees in the page viewer.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.core import Confidentiality, Document, RunDocument
from backend.services.parser.pdf_parser import build_page_labels, load
from backend.services.parser.section_map import Section, build_section_map


@dataclass(frozen=True)
class PageText:
    pdf_page: int
    printed_page: int
    text: str


@dataclass(frozen=True)
class DocumentView:
    """One document, as the research subsystem is allowed to see it."""

    document_id: int
    doc_id: str
    file_name: str
    doc_type: str
    confidentiality: Confidentiality
    checksum: str
    version_label: str | None
    published_on: str | None
    page_count: int
    is_scanned: bool
    stored_path: str
    pages: tuple[PageText, ...]
    sections: tuple[Section, ...]

    def section_for(self, pdf_page: int) -> Section | None:
        """The section a page sits in, for the chunk's metadata."""
        for section in self.sections:
            if section.pdf_start <= pdf_page <= section.pdf_end:
                return section
        return None


def documents_for_case(db: Session, run_id: str) -> list[Document]:
    """The documents belonging to one case, and no other.

    Membership is `RunDocument`, which is how Prospect already keeps one
    issuer's papers out of another's appraisal. Honouring the same table is
    what stops a research answer citing the wrong issuer.
    """
    rows = db.execute(
        select(Document)
        .join(RunDocument, RunDocument.document_id == Document.id)
        .where(RunDocument.run_id == run_id)
        .order_by(Document.id)
    ).scalars().all()
    return list(rows)


@lru_cache(maxsize=16)
def _parsed(stored_path: str, checksum: str) -> tuple[tuple[PageText, ...],
                                                      tuple[Section, ...]]:
    """Parse once per file, keyed on the checksum.

    Keyed on the checksum and not the path, for the same reason the OCR cache
    is: the bytes are the document. A re-ingested file at a new path with the
    same checksum reuses this; an edited file with the same path does not.
    """
    doc = load(stored_path)
    labels = build_page_labels(doc)
    pages = tuple(
        PageText(pdf_page=n, printed_page=labels.get(n, n), text=doc.page(n).text)
        for n in range(1, doc.page_count + 1)
    )
    return pages, tuple(build_section_map(doc))


def view(document: Document) -> DocumentView | None:
    """Read one registered document. None when its bytes are not on disk."""
    path = Path(document.stored_path)
    if not path.exists():
        return None
    try:
        pages, sections = _parsed(str(path), document.checksum_sha256)
    except Exception:                      # a file this package cannot read
        return None
    return DocumentView(
        document_id=document.id,
        doc_id=document.doc_id,
        file_name=document.file_name,
        doc_type=document.doc_type.value,
        confidentiality=document.confidentiality,
        checksum=document.checksum_sha256,
        version_label=document.version_label,
        published_on=document.published_on,
        page_count=document.page_count,
        is_scanned=document.is_scanned,
        stored_path=str(path),
        pages=pages,
        sections=sections,
    )
