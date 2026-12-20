"""Document ingestion.

A file entering the system is recorded before anything reads it: what it is,
who it came from, how sensitive it is, and the hash of its bytes. Uploads
are content-addressed and never overwritten, so a later run can always be
replayed against exactly the bytes the first one saw.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models import Confidentiality, Document, DocumentType, RunDocument
from backend.models.core import utcnow
from backend.services.audit import record
from backend.services.parser.pdf_parser import sha256_file


@dataclass
class Classification:
    doc_type: DocumentType
    confidentiality: Confidentiality
    source_owner: str
    version_label: str | None = None
    effective_date: str | None = None
    retrieved_at: str | None = None


#: Matched against the file name, first hit wins.
#:
#: Order is the whole of the logic here, and two of these rules overlap on
#: purpose. "POSTANCHOR_PARAMETERS_TONBO.pdf" contains the word anchor and is
#: not the anchor allocation letter -- it is the exchange's post-anchor
#: parameters, and filing it as an anchor document meant the allocation
#: fields were read from it and failed. "Chittorgarh, Investorg gain, NSE
#: Link.docx" contains NSE and is not an exchange filing -- it is a list of
#: links to public portals. So the narrow, named patterns are tried before
#: the broad ones that would otherwise swallow them.
_RULES: list[tuple[re.Pattern, Classification]] = [
    (re.compile(r"\brhp\b|red[ _-]?herring|prospectus", re.I),
     Classification(DocumentType.RHP, Confidentiality.PUBLIC, "Issuer")),
    (re.compile(r"price[ _]?band", re.I),
     Classification(DocumentType.PRICE_BAND_AD, Confidentiality.PUBLIC, "Issuer advertisement")),
    (re.compile(r"financial[ _]results|unaudited|outcome[ _]?(of|bm)", re.I),
     Classification(DocumentType.RESULTS, Confidentiality.PUBLIC, "Issuer filing with the exchange")),
    (re.compile(r"rating", re.I),
     Classification(DocumentType.RATING, Confidentiality.INTERNAL, "Rating agency")),
    (re.compile(r"investment[ _]policy|equity_investments|ipo_extract", re.I),
     Classification(DocumentType.POLICY, Confidentiality.CONFIDENTIAL, "AU Bank - Investment Policy owner",
                    "2026.10-redacted-extract")),
    (re.compile(r"exposure", re.I),
     Classification(DocumentType.EXPOSURE, Confidentiality.CONFIDENTIAL, "AU Bank - Treasury", None, "2026-09-30")),
    # before the exchange rule: a list of portal links names NSE too
    (re.compile(r"chittorgarh|investorgain|snapshot|\blinks?\b", re.I),
     Classification(DocumentType.SNAPSHOT, Confidentiality.PUBLIC, "Public portal")),
    # before the anchor rule: "postanchor parameters" is an exchange file
    (re.compile(r"\bnse\b|issue[ _]information|post[ _]?anchor|parameters", re.I),
     Classification(DocumentType.EXCHANGE, Confidentiality.PUBLIC, "NSE")),
    (re.compile(r"anchor", re.I),
     Classification(DocumentType.ANCHOR, Confidentiality.PUBLIC, "Lead manager / BSE")),
    (re.compile(r"expected|template|working|note", re.I),
     Classification(DocumentType.TEMPLATE, Confidentiality.INTERNAL, "AU Bank - DCM")),
]

_DEFAULT = Classification(DocumentType.SNAPSHOT, Confidentiality.INTERNAL, "Unclassified")


#: The package arranges files in named folders; that is stronger evidence of
#: what a file is than its name. The expected outputs are both called after
#: the issuer and would otherwise be read as public snapshots.
_FOLDER_RULES: list[tuple[re.Pattern, Classification]] = [
    (re.compile(r"expected[ _]?output", re.I),
     Classification(DocumentType.TEMPLATE, Confidentiality.INTERNAL,
                    "AU Bank - DCM", "sample output")),
    (re.compile(r"governance", re.I),
     Classification(DocumentType.TEMPLATE, Confidentiality.INTERNAL,
                    "AU Bank - DCM", "governance")),
    (re.compile(r"redacted|internal", re.I),
     Classification(DocumentType.POLICY, Confidentiality.CONFIDENTIAL,
                    "AU Bank - Investment Policy owner")),
]


#: Registered and audited, but never read for a figure about the issuer, so a
#: publication date would not change anything.
NOT_EVIDENCE = frozenset({DocumentType.TEMPLATE, DocumentType.PREVIOUS_NOTE,
                          DocumentType.POLICY, DocumentType.EXPOSURE})


def classify(file_name: str, folder: str = "") -> Classification:
    """Best guess at what a file is. A reviewer can correct it afterwards.

    The file name is tried first because it is the more specific signal; the
    folder decides only what the name leaves open.
    """
    for pattern, cls in _RULES:
        if pattern.search(file_name):
            return cls
    for pattern, cls in _FOLDER_RULES:
        if pattern.search(folder):
            return cls
    return _DEFAULT


def next_doc_id(db: Session, doc_type: DocumentType) -> str:
    prefix = f"{doc_type.value.upper()}-"
    existing_ids = db.execute(
        select(Document.doc_id).where(Document.doc_id.like(f"{prefix}%"))
    ).scalars().all()
    highest = 0
    for doc_id in existing_ids:
        tail = doc_id[len(prefix):]
        if tail.isdigit():
            highest = max(highest, int(tail))
    return f"{prefix}{highest + 1:03d}"


def ingest_file(
    db: Session,
    run_id: str,
    source_path: str | Path,
    *,
    file_name: str | None = None,
    override: Classification | None = None,
    actor: str = "system",
) -> Document:
    """Register one file and copy it into content-addressed storage."""
    source_path = Path(source_path)
    if not source_path.exists():
        raise FileNotFoundError(source_path)

    name = file_name or source_path.name
    checksum = sha256_file(source_path)

    existing = db.execute(
        select(Document).where(Document.checksum_sha256 == checksum)
    ).scalar_one_or_none()
    if existing:
        link(db, run_id, existing, actor)
        record(db, run_id, "document.already_present", subject=existing.doc_id,
               source_ref=name, actor=actor,
               reason="a file with these exact bytes is already registered")
        return existing

    cls = override or classify(name, str(source_path.parent))
    stored = settings.storage_dir / "documents" / checksum[:2] / f"{checksum}{source_path.suffix}"
    stored.parent.mkdir(parents=True, exist_ok=True)
    if not stored.exists():
        shutil.copy2(source_path, stored)

    page_count, is_scanned = _probe(stored)
    published, basis = publication_date(name, stored, cls.doc_type)

    doc = Document(
        doc_id=next_doc_id(db, cls.doc_type),
        file_name=name,
        stored_path=str(stored),
        doc_type=cls.doc_type,
        version_label=cls.version_label,
        effective_date=cls.effective_date,
        source_owner=cls.source_owner,
        confidentiality=cls.confidentiality,
        checksum_sha256=checksum,
        page_count=page_count,
        is_scanned=is_scanned,
        retrieved_at=cls.retrieved_at,
        published_on=published, published_basis=basis, fetched_at=utcnow(),
        parse_state="parsed" if page_count else "unparsed",
    )
    db.add(doc)
    db.flush()
    link(db, run_id, doc, actor)

    record(
        db, run_id, "document.ingested", actor=actor, subject=doc.doc_id,
        source_ref=name,
        payload={
            "doc_type": cls.doc_type.value,
            "confidentiality": cls.confidentiality.value,
            "source_owner": cls.source_owner,
            "checksum_sha256": checksum,
            "page_count": page_count,
            "is_scanned": is_scanned,
            "retrieved_at": cls.retrieved_at,
            "published_on": published,
            "published_basis": basis,
        },
    )
    return doc


def link(db: Session, run_id: str, doc: Document, actor: str = "system") -> None:
    """Make a document part of one review case. Other cases do not see it."""
    if not belongs(db, run_id, doc.id):
        db.add(RunDocument(run_id=run_id, document_id=doc.id, added_by=actor))
        db.flush()


def documents_of(db: Session, run_id: str) -> list[Document]:
    """The documents of one case, in the order they were registered."""
    return list(db.execute(
        select(Document).join(RunDocument, RunDocument.document_id == Document.id)
        .where(RunDocument.run_id == run_id).order_by(Document.id)
    ).scalars().all())


def belongs(db: Session, run_id: str, document_id: int) -> bool:
    return db.execute(select(RunDocument).where(
        RunDocument.run_id == run_id, RunDocument.document_id == document_id
    )).scalar_one_or_none() is not None


_MONTHS = ["january", "february", "march", "april", "may", "june", "july",
           "august", "september", "october", "november", "december"]
_LONG_DATE = re.compile(
    "(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),?\s+(20\d\d)", re.I)
_CAPTURED = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2}),\s+\d{1,2}:\d{2}\s*[AP]M")
_IN_NAME = re.compile(r"(?<!\d)(\d{2})[._-]?(\d{2})[._-]?(20\d\d)(?!\d)")
_DATE_CUE = {
    DocumentType.RHP: r"dated\s+",
    DocumentType.ANCHOR: r"date:\s*",
    DocumentType.RESULTS: r"date:\s*",
    DocumentType.RATING: r"rating rationale\s+",
}


def publication_date(name: str, path: Path,
                     doc_type: DocumentType) -> tuple[str | None, str | None]:
    """When the public could first read this, and how that is known.

    Only a date the document states about itself is used. Where there is none
    the date stays unknown, and an unknown date keeps the document out of a
    point-in-time appraisal until a reviewer supplies one.
    """
    text = ""
    if path.suffix.lower() == ".pdf":
        try:
            from backend.services.parser.pdf_parser import load

            text = " ".join(load(str(path)).page(1).text.split())
        except Exception:  # noqa: BLE001 - an unreadable date is an unknown date
            text = ""
    if text and doc_type == DocumentType.EXCHANGE:
        m = _CAPTURED.search(text)
        if m:
            mm, dd, yy = (int(x) for x in m.groups())
            return _iso(2000 + yy, mm, dd), (
                f"page captured {m.group(0)}; published no later than that")
    if text and doc_type in _DATE_CUE:
        m = re.search(_DATE_CUE[doc_type] + _LONG_DATE.pattern, text, re.I)
        if m:
            month = _MONTHS.index(m.group(1).lower()) + 1
            return (_iso(int(m.group(3)), month, int(m.group(2))),
                    f'stated on page 1: "{m.group(0)}"')
    m = _IN_NAME.search(name)
    if m:
        dd, mm, yyyy = (int(x) for x in m.groups())
        iso = _iso(yyyy, mm, dd)
        if iso:
            return iso, f"from the file name: {m.group(0)}"
    return None, None


def _iso(year: int, month: int, day: int) -> str | None:
    from datetime import date

    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _probe(path: Path) -> tuple[int, bool]:
    """Page count, and whether the file needs optical character recognition."""
    if path.suffix.lower() != ".pdf":
        return 0, False
    try:
        from backend.services.parser.pdf_parser import ParsedDocument

        doc = ParsedDocument(path)
        pages, ratio = doc.page_count, doc.scanned_ratio()
        doc.close()
        return pages, ratio > 0.5
    except Exception:  # noqa: BLE001 - a file we cannot open is still registered
        return 0, False


def ingest_directory(db: Session, run_id: str, root: str | Path,
                     actor: str = "system") -> list[Document]:
    """Register every document under a folder, in a stable order."""
    root = Path(root)
    wanted = {".pdf", ".docx", ".xlsx", ".pptx"}
    files = sorted(
        (p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in wanted),
        key=lambda p: str(p).lower(),
    )
    out = [ingest_file(db, run_id, p, actor=actor) for p in files]
    db.commit()
    return out
