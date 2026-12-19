"""The audit trail: reading it, and checking it still holds."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import AuditEvent, Run
from backend.routers.deps import get_run
from backend.schemas.api import AuditOut, ChainOut
from backend.services import audit

router = APIRouter(prefix="/api/runs/{run_id}/audit", tags=["audit"])


@router.get("", response_model=list[AuditOut])
def timeline(run: Run = Depends(get_run), db: Session = Depends(get_db),
             limit: int = Query(default=500, ge=1, le=5000)) -> list[AuditOut]:
    rows = db.execute(
        select(AuditEvent).where(AuditEvent.run_id == run.run_id)
        .order_by(AuditEvent.seq.desc()).limit(limit)).scalars().all()
    return [AuditOut(
        seq=e.seq, actor=e.actor, actor_kind=e.actor_kind, action=e.action,
        subject=e.subject, source_ref=e.source_ref, before_value=e.before_value,
        after_value=e.after_value, reason=e.reason, payload=e.payload, at=e.at,
        prev_hash=e.prev_hash, entry_hash=e.entry_hash) for e in rows]


@router.get("/verify", response_model=ChainOut)
def verify(run: Run = Depends(get_run),
           db: Session = Depends(get_db)) -> ChainOut:
    """Recompute every hash. A broken link names the event it broke at."""
    return ChainOut(**audit.verify_chain(db, run.run_id).to_dict())


@router.get("/export", response_class=PlainTextResponse)
def export(run: Run = Depends(get_run),
           db: Session = Depends(get_db)) -> PlainTextResponse:
    """The chain as CSV, with its integrity stated in the header."""
    import csv
    import io

    report = audit.verify_chain(db, run.run_id)
    buffer = io.StringIO()
    buffer.write(f"# Prospect audit trail, run {run.run_id}\n")
    buffer.write(f"# Chain integrity: {'INTACT' if report.intact else 'BROKEN'}"
                 f" — {report.detail}\n")
    writer = csv.DictWriter(buffer, fieldnames=audit.CSV_COLUMNS,
                            extrasaction="ignore")
    writer.writeheader()
    writer.writerows(audit.export_rows(db, run.run_id))
    return PlainTextResponse(
        buffer.getvalue(), media_type="text/csv",
        headers={"Content-Disposition":
                 f'attachment; filename="audit_{run.run_id}.csv"'})
