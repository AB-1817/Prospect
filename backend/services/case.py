"""One review case: its documents, its exposure position, its appraisal.

Everything that assembles an appraisal goes through here, so there is one
place that decides which documents a case may use. A bundled file that was
never registered to the case is not consulted.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.models.core import DocumentType, Run
from backend.services.engine import appraisal as appraisal_mod
from backend.services.engine.appraisal import Appraisal
from backend.services.exposure import ExposurePosition, read_exposure
from backend.services.ingest import belongs, documents_of  # noqa: F401


def exposure_for(db: Session, run_id: str) -> ExposurePosition | None:
    """The exposure summary registered to this case, if there is one.

    The slide is an internal position with no publication date, so a decision
    date does not exclude it. Its own "as on" date travels with it instead.
    """
    for doc in documents_of(db, run_id):
        if doc.doc_type == DocumentType.EXPOSURE:
            position = read_exposure(doc.stored_path)
            position.source_document = doc.file_name
            return position
    return None


def readings(db: Session, run_id: str) -> dict[str, str]:
    """What the extraction did with each field: verified, failed, missing.

    A field absent from this map was never attempted, which is a different
    thing from a field that was read and found nothing -- the distinction a
    qualitative disclosure lives or dies by.
    """
    from sqlalchemy import select

    from backend.models.core import ExtractedField

    out: dict[str, str] = {}
    rows = db.execute(select(ExtractedField.field_key, ExtractedField.status)
                      .where(ExtractedField.run_id == run_id)
                      .order_by(ExtractedField.id)).all()
    rank = {"missing": 0, "failed": 1, "verified": 2}
    for key, status in rows:
        name = status.value.lower()
        if rank.get(name, 0) >= rank.get(out.get(key, ""), -1):
            out[key] = name
    return out


def current(db: Session, run: Run, as_of: str | None = None) -> Appraisal:
    return appraisal_mod.build(
        db, run.run_id, issuer=run.issuer, exposure=exposure_for(db, run.run_id),
        model_name=run.model_name or "", as_of=as_of)


def register(db: Session, run_id: str) -> list[dict]:
    """The documents of a case as the outputs list them."""
    return [{"file_name": d.file_name, "doc_type": d.doc_type.value,
             "page_count": d.page_count,
             "confidentiality": d.confidentiality.value,
             "checksum_sha256": d.checksum_sha256,
             "published_on": d.published_on}
            for d in documents_of(db, run_id)]
