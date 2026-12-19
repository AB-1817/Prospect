"""Outputs: generating a version, and downloading one."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import Confidentiality, Document, OutputVersion, Run
from backend.routers.analysis import _exposure
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import OutputOut, ReleaseIn
from backend.services.output import paths, release
from backend.services.output.reconciler import NotReconciled
from backend.services.output.release import NothingToRelease

router = APIRouter(prefix="/api", tags=["outputs"])

MEDIA = {".xlsx": "application/vnd.openxmlformats-officedocument."
                  "spreadsheetml.sheet",
         ".docx": "application/vnd.openxmlformats-officedocument."
                  "wordprocessingml.document",
         ".csv": "text/csv"}


def _out(row: OutputVersion) -> OutputOut:
    return OutputOut(
        id=row.id, kind=row.kind, version=row.version,
        checksum_sha256=row.checksum_sha256, reconciled=row.reconciled,
        reconcile_report=row.reconcile_report, policy_hash=row.policy_hash,
        model_name=row.model_name, created_at=row.created_at)


@router.get("/runs/{run_id}/outputs", response_model=list[OutputOut])
def list_outputs(run: Run = Depends(get_run),
                 db: Session = Depends(get_db)) -> list[OutputOut]:
    rows = db.execute(
        select(OutputVersion).where(OutputVersion.run_id == run.run_id)
        .order_by(OutputVersion.kind, OutputVersion.version.desc())
    ).scalars().all()
    return [_out(r) for r in rows]


@router.post("/runs/{run_id}/outputs", status_code=status.HTTP_201_CREATED)
def generate(body: ReleaseIn, run: Run = Depends(get_run),
             db: Session = Depends(get_db),
             who: Caller = Depends(caller)) -> dict:
    """Build every output, reconcile the workbook, and record the version."""
    who.require_at_least("reviewer", "releasing a set of outputs")

    documents = [
        {"file_name": d.file_name, "doc_type": d.doc_type.value,
         "page_count": d.page_count,
         "confidentiality": d.confidentiality.value,
         "checksum_sha256": d.checksum_sha256}
        for d in db.execute(select(Document).order_by(Document.id)).scalars().all()
    ]

    try:
        result = release.release(
            db, run.run_id, reviewer=(body.reviewer or who.name),
            narrative=body.narrative, exposure=_exposure(),
            model_name=run.model_name or "", documents=documents)
    except NothingToRelease as empty:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"error": empty.detail, "withheld": empty.withheld}) from empty
    except NotReconciled as refused:
        # A refusal is a result, not a server fault. The report says which
        # cell diverged and by how much, so the caller can act on it.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"error": "the workbook did not reconcile, so nothing was "
                             "released",
                    "report": refused.report.to_dict()}) from refused

    run.stage = "outputs"
    db.commit()
    return result.to_dict()


@router.get("/outputs/{output_id}/download")
def download(output_id: int, db: Session = Depends(get_db),
             who: Caller = Depends(caller)) -> FileResponse:
    row = db.get(OutputVersion, output_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such output")
    if not row.reconciled and row.kind == "working":
        who.require_at_least(
            "admin", "downloading a workbook that failed to reconcile")
    path = Path(row.path)
    if not path.exists():
        raise HTTPException(
            status.HTTP_410_GONE,
            f"version {row.version} of the {row.kind} is recorded but its file "
            f"is no longer on disk. Its checksum was "
            f"{row.checksum_sha256[:16]}...")
    if paths.sha256_file(path) != row.checksum_sha256:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "the file on disk no longer matches the checksum recorded when it "
            "was released. It has been changed outside the system and will "
            "not be served.")
    stem, ext = paths.KINDS[row.kind]
    return FileResponse(path, media_type=MEDIA.get(ext,
                                                   "application/octet-stream"),
                        filename=f"{stem}_{row.run_id}_v{row.version}{ext}")
