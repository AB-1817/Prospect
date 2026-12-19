"""Extraction: running a pass, and reading what it produced."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import Document, ExtractedField, Run, VerificationStatus
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import ExtractionIn, FieldOut
from backend.services import audit, conflicts
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.gemini import cache_stats
from backend.services.extractor.pipeline import ExtractionPipeline, may_send
from backend.services.extractor.providers import get_extractor
from backend.services.ingest import belongs, documents_of
from backend.services.parser import ocr


def _has_readable_text(doc: Document) -> bool:
    """Can anything be read from this document at all?

    A scan is not unreadable, it is unread until recognition has run. Once
    `python -m backend.ocr_pass` has cached its words, the parser serves its
    pages like any other and the field is extracted from it normally. Before
    that, there is nothing on the page to route to or to quote, so it is
    skipped and the exception report states the gap.
    """
    return not doc.is_scanned or ocr.has_words(doc.checksum_sha256)


router = APIRouter(prefix="/api/runs/{run_id}", tags=["extraction"])


def _out(ef: ExtractedField, document_name: str | None = None) -> FieldOut:
    return FieldOut(
        id=ef.id, field_key=ef.field_key, label=ef.label, group=ef.group,
        criticality=ef.criticality.value, status=ef.status.value,
        raw_value=ef.raw_value, canonical_value=ef.canonical_text,
        canonical_unit=ef.canonical_unit, unit=ef.unit, period=ef.period,
        document_id=ef.document_id,
        document_name=document_name or (ef.document.file_name
                                        if ef.document else None),
        page=ef.page, quote=ef.quote, bbox=ef.bbox,
        model_confidence=ef.model_confidence, missing_reason=ef.missing_reason,
        gate_report=ef.gate_report, pass_index=ef.pass_index,
        model_name=ef.model_name, created_at=ef.created_at,
    )


@router.get("/fields", response_model=list[FieldOut])
def list_fields(run: Run = Depends(get_run), db: Session = Depends(get_db),
                status_filter: str | None = Query(default=None, alias="status"),
                group: str | None = Query(default=None)) -> list[FieldOut]:
    query = select(ExtractedField).where(ExtractedField.run_id == run.run_id)
    if status_filter:
        try:
            query = query.where(
                ExtractedField.status == VerificationStatus(status_filter))
        except ValueError:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"unknown status {status_filter!r}; expected one of "
                + ", ".join(s.value for s in VerificationStatus)) from None
    if group:
        query = query.where(ExtractedField.group == group)
    rows = db.execute(query.order_by(ExtractedField.field_key,
                                     ExtractedField.pass_index)).scalars().all()
    return [_out(r) for r in rows]


@router.get("/fields/{field_key}", response_model=list[FieldOut])
def read_field(field_key: str, run: Run = Depends(get_run),
               db: Session = Depends(get_db)) -> list[FieldOut]:
    """Every reading of one field, including the second pass."""
    rows = db.execute(
        select(ExtractedField).where(ExtractedField.run_id == run.run_id,
                                     ExtractedField.field_key == field_key)
        .order_by(ExtractedField.pass_index, ExtractedField.id)
    ).scalars().all()
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no reading of {field_key!r} in this run")
    return [_out(r) for r in rows]


@router.get("/catalogue")
def catalogue() -> dict:
    """The field catalogue, so a screen can show what has not been read yet."""
    cat = load_catalogue()
    return {
        "version": cat.version, "digest": cat.digest,
        "fields": [
            {"key": s.key, "label": s.label, "group": s.group,
             "unit": s.unit, "period": s.period, "source": s.source,
             "criticality": s.criticality, "second_pass": s.second_pass}
            for s in cat
        ],
    }


@router.post("/extraction", status_code=status.HTTP_202_ACCEPTED)
def run_extraction(body: ExtractionIn, run: Run = Depends(get_run),
                   db: Session = Depends(get_db),
                   who: Caller = Depends(caller)) -> dict:
    """Read fields out of one document, or out of every document in turn."""
    who.require_at_least("analyst", "running an extraction pass")

    llm = get_extractor()
    if not llm.available:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "no extraction model is configured. Set GROQ_API_KEY or GEMINI_API_KEY in the "
            "environment. Every other screen works without it; only reading "
            "new fields out of a document needs a model.")

    if body.document_id is not None:
        doc = db.get(Document, body.document_id)
        if doc is None or not belongs(db, run.run_id, doc.id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such document in this case")
        targets = [doc]
    else:
        targets = documents_of(db, run.run_id)

    # The model runs on someone else's machine. Only public papers go to it,
    # whoever is asking.
    readable = [d for d in targets if who.may_read(d.confidentiality)
                and may_send(llm, d)]
    skipped = [d.file_name for d in targets if d not in readable]

    pipeline = ExtractionPipeline(db, run.run_id, llm=llm)
    reports = []
    for doc in readable:
        if doc.page_count == 0 or not _has_readable_text(doc):
            continue
        report = pipeline.run(doc, only=body.only)
        reports.append({"document": doc.file_name, **report.summary()})

    opened = conflicts.scan(db, run.run_id)
    run.model_name = llm.model
    audit.record(db, run.run_id, "extraction.run", actor=who.name,
                 actor_kind="human",
                 subject=f"{len(reports)} document(s)",
                 payload={"reports": reports, "conflicts_opened": len(opened),
                          "skipped_for_classification": skipped})
    db.commit()
    return {"reports": reports, "conflicts_opened": len(opened),
            "skipped_for_classification": skipped,
            "cache": cache_stats()}


@router.post("/conflicts/scan")
def rescan_conflicts(run: Run = Depends(get_run),
                     db: Session = Depends(get_db),
                     who: Caller = Depends(caller)) -> dict:
    opened = conflicts.scan(db, run.run_id)
    return {"opened": len(opened),
            "field_keys": [c.field_key for c in opened]}
