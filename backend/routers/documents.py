"""Documents: the register, and the pages behind every citation.

The page endpoint is what makes click-to-source real. It renders one page of
one document and, when a bounding box is supplied, draws it on the image. A
reviewer checking a figure sees the sentence highlighted on the page it was
read from, without leaving the screen.
"""

from __future__ import annotations

import shutil
import tempfile
from datetime import date
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

from backend.config import settings
from backend.db import get_db
from backend.models.core import Document, Run
from backend.routers.deps import Caller, caller, get_document, get_run
from backend.schemas.api import (
    DocumentClassificationIn,
    DocumentOut,
    PublicationDateIn,
)
from backend.services import audit, ingest, rationale
from backend.services.engine.appraisal import admissible
from backend.services.parser.pdf_parser import build_page_labels, load

router = APIRouter(prefix="/api", tags=["documents"])

#: Rendering scale. Two is legible on a laptop without being slow.
ZOOM = 2.0


def _out(doc: Document, who: Caller, as_of: str | None = None) -> DocumentOut:
    ok, why = admissible(doc, as_of)
    return DocumentOut(
        published_on=doc.published_on, published_basis=doc.published_basis,
        admissible=ok, excluded_because=why,
        id=doc.id, doc_id=doc.doc_id, file_name=doc.file_name,
        doc_type=doc.doc_type.value, confidentiality=doc.confidentiality.value,
        checksum_sha256=doc.checksum_sha256, page_count=doc.page_count,
        is_scanned=doc.is_scanned, parse_state=doc.parse_state,
        version_label=doc.version_label, effective_date=doc.effective_date,
        source_owner=doc.source_owner, retrieved_at=doc.retrieved_at,
        notes=doc.notes, ingested_at=doc.ingested_at, rank=doc.rank,
        readable=who.may_read(doc.confidentiality),
    )


@router.get("/runs/{run_id}/documents", response_model=list[DocumentOut])
def list_documents(run: Run = Depends(get_run), db: Session = Depends(get_db),
                   who: Caller = Depends(caller)) -> list[DocumentOut]:
    return [_out(d, who, run.decision_date)
            for d in ingest.documents_of(db, run.run_id)]


@router.put("/runs/{run_id}/documents/{document_id}/publication-date",
            response_model=DocumentOut)
def set_publication_date(body: PublicationDateIn,
                         doc: Document = Depends(get_document),
                         run: Run = Depends(get_run),
                         db: Session = Depends(get_db),
                         who: Caller = Depends(caller)) -> DocumentOut:
    """Record when the public could first read a document that does not say."""
    who.require_at_least("reviewer", "recording a publication date")
    if not ingest.belongs(db, run.run_id, doc.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "that document is not part of this case")
    reason = rationale.require(body.rationale)
    try:
        day = date.fromisoformat(body.published_on).isoformat()
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"{body.published_on} is not a calendar date") from None
    before, doc.published_on = doc.published_on, day
    doc.published_basis = f"recorded by {who.name}: {reason}"[:256]
    audit.record(db, run.run_id, "document.publication_date_set",
                 actor=who.name, actor_kind="human", subject=doc.doc_id,
                 before=before, after=day, reason=reason,
                 payload={"user_id": who.id}, commit=False)
    db.commit()
    return _out(doc, who, run.decision_date)


@router.put("/runs/{run_id}/documents/{document_id}/classification",
            response_model=DocumentOut)
def reclassify_document(body: DocumentClassificationIn,
                        doc: Document = Depends(get_document),
                        run: Run = Depends(get_run),
                        db: Session = Depends(get_db),
                        who: Caller = Depends(caller)) -> DocumentOut:
    """Correct a document's type or confidentiality when its file name misled ingestion."""
    who.require_at_least("reviewer", "reclassifying a document")
    if not ingest.belongs(db, run.run_id, doc.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "that document is not part of this case")
    reason = rationale.require(body.rationale)
    before = f"{doc.doc_type.value} / {doc.confidentiality.value}"
    doc.doc_type = body.doc_type
    doc.confidentiality = body.confidentiality
    after = f"{doc.doc_type.value} / {doc.confidentiality.value}"
    audit.record(db, run.run_id, "document.reclassified",
                 actor=who.name, actor_kind="human", subject=doc.doc_id,
                 before=before, after=after, reason=reason,
                 payload={"user_id": who.id}, commit=False)
    db.commit()
    return _out(doc, who, run.decision_date)


@router.post("/runs/{run_id}/documents", response_model=list[DocumentOut],
             status_code=status.HTTP_201_CREATED)
async def upload(files: list[UploadFile] = File(...),
                 run: Run = Depends(get_run), db: Session = Depends(get_db),
                 who: Caller = Depends(caller)) -> list[DocumentOut]:
    """Register uploaded files. Classification is by name and folder."""
    who.require_at_least("analyst", "uploading documents")
    out: list[Document] = []
    with tempfile.TemporaryDirectory() as scratch:
        for upload_file in files:
            name = Path(upload_file.filename or "upload").name
            staged = Path(scratch) / name
            with open(staged, "wb") as fh:
                shutil.copyfileobj(upload_file.file, fh)
            out.append(ingest.ingest_file(db, run.run_id, staged,
                                          file_name=name, actor=who.name))
    db.commit()
    return [_out(d, who) for d in out]


@router.post("/runs/{run_id}/documents/ingest-bundled",
             response_model=list[DocumentOut])
def ingest_bundled(run: Run = Depends(get_run), db: Session = Depends(get_db),
                   who: Caller = Depends(caller)) -> list[DocumentOut]:
    """Register the documents shipped with the prototype, for the demo path."""
    root = settings.sources_dir
    if not root.exists():
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no bundled sources at {root}")
    docs = ingest.ingest_directory(db, run.run_id, root, actor=who.name)
    return [_out(d, who) for d in docs]


@router.get("/documents/{document_id}", response_model=DocumentOut)
def read_document(doc: Document = Depends(get_document),
                  who: Caller = Depends(caller)) -> DocumentOut:
    return _out(doc, who)


@router.get("/documents/{document_id}/pages/{page}.png")
def page_image(
    page: int,
    doc: Document = Depends(get_document),
    who: Caller = Depends(caller),
    x0: float | None = Query(default=None),
    y0: float | None = Query(default=None),
    x1: float | None = Query(default=None),
    y1: float | None = Query(default=None),
    printed: bool = Query(default=True,
                          description="Treat `page` as the number printed on "
                                      "the page rather than its index in the "
                                      "file. The two differ in most "
                                      "prospectuses."),
) -> Response:
    """One page, optionally with the cited sentence boxed on it."""
    who.require_read(doc)
    if doc.stored_path.lower().endswith(".pdf") is False:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            "only PDF documents can be rendered")

    import fitz

    parsed = load(doc.stored_path)
    index = page
    if printed:
        labels = build_page_labels(parsed)
        inverse = {label: idx for idx, label in labels.items()}
        index = inverse.get(page, page)
    if not 1 <= index <= parsed.page_count:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"{doc.file_name} has {parsed.page_count} pages; "
                            f"page {page} resolves to index {index}")

    with fitz.open(doc.stored_path) as pdf:
        pdf_page = pdf[index - 1]
        if None not in (x0, y0, x1, y1):
            pad = 2.0
            rect = fitz.Rect(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
            annot = pdf_page.add_rect_annot(rect)
            annot.set_colors(stroke=(0.96, 0.74, 0.12),
                             fill=(1.0, 0.93, 0.6))
            annot.set_opacity(0.35)
            annot.set_border(width=1.4)
            annot.update()
        pixmap = pdf_page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM))
        data = pixmap.tobytes("png")

    return Response(content=data, media_type="image/png",
                    headers={"Cache-Control": "private, max-age=600",
                             "X-Prospect-Page-Index": str(index),
                             "X-Prospect-Page-Printed": str(page)})


@router.get("/documents/{document_id}/text")
def page_text(page: int = Query(..., ge=1),
              doc: Document = Depends(get_document),
              who: Caller = Depends(caller),
              printed: bool = Query(default=True)) -> dict:
    """The text of one page, for a reviewer who would rather read than look."""
    who.require_read(doc)
    parsed = load(doc.stored_path)
    index = page
    if printed:
        inverse = {label: idx
                   for idx, label in build_page_labels(parsed).items()}
        index = inverse.get(page, page)
    if not 1 <= index <= parsed.page_count:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such page")
    return {"document_id": doc.id, "printed_page": page, "pdf_index": index,
            "text": parsed.page(index).text}
