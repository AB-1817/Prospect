"""Outputs: drafting a set, approving it, and downloading one file of it."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import OutputVersion, Release, Run
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import ApprovalIn, OutputOut, ReleaseIn
from backend.services import case, rationale, release_control
from backend.services.output import paths, release
from backend.services.output.reconciler import NotReconciled
from backend.services.output.release import EvidenceMoved, NothingToRelease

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
        model_name=row.model_name, created_at=row.created_at,
        release_id=row.release_id, status=row.status or "draft")


@router.get("/runs/{run_id}/outputs", response_model=list[OutputOut])
def list_outputs(run: Run = Depends(get_run),
                 db: Session = Depends(get_db)) -> list[OutputOut]:
    rows = db.execute(
        select(OutputVersion).where(OutputVersion.run_id == run.run_id)
        .order_by(OutputVersion.kind, OutputVersion.version.desc())
    ).scalars().all()
    return [_out(r) for r in rows]


@router.get("/runs/{run_id}/releases")
def list_releases(run: Run = Depends(get_run),
                  db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(Release).where(Release.run_id == run.run_id)
                      .order_by(Release.id.desc())).scalars().all()
    return [release_control.describe(r) for r in rows]


@router.get("/runs/{run_id}/release-readiness")
def readiness(run: Run = Depends(get_run), db: Session = Depends(get_db),
              who: Caller = Depends(caller)) -> dict:
    """Everything that stands between the current draft and a final release."""
    return release_control.readiness(db, run, who.user)


@router.post("/runs/{run_id}/outputs", status_code=status.HTTP_201_CREATED)
def generate(body: ReleaseIn, run: Run = Depends(get_run),
             db: Session = Depends(get_db),
             who: Caller = Depends(caller)) -> dict:
    """Build a draft set, reconcile the workbook, and record the version."""
    who.require_at_least("reviewer", "generating a draft release")
    result = _build(lambda: release.release(
        db, run.run_id, reviewer=who.name, user=who.user, issuer=run.issuer,
        narrative=body.narrative, exposure=case.exposure_for(db, run.run_id),
        model_name=run.model_name or ""))
    run.stage = "outputs"
    db.commit()
    return result


@router.post("/runs/{run_id}/releases/{release_id}/approve",
             status_code=status.HTTP_201_CREATED)
def approve(release_id: int, body: ApprovalIn, run: Run = Depends(get_run),
            db: Session = Depends(get_db),
            who: Caller = Depends(caller)) -> dict:
    """Approve the current draft and write the final, approved files."""
    try:
        note = rationale.require(body.note, "the approval note")
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    try:
        result = _build(lambda: release_control.approve(
            db, run, release_id, user=who.user, note=note))
    except release_control.NotPermitted as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except release_control.ReleaseBlocked as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"error": str(exc),
                    "blockers": [b.to_dict() for b in exc.blockers]}) from exc
    run.stage = "approved"
    db.commit()
    return result


def _build(make) -> dict:
    try:
        return make().to_dict()
    except NothingToRelease as empty:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"error": empty.detail, "withheld": empty.withheld}) from empty
    except EvidenceMoved as moved:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail={"error": str(moved)}) from moved
    except NotReconciled as refused:
        # A refusal is a result, not a server fault. The report says which
        # cell diverged and by how much, so the caller can act on it.
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={"error": "the workbook did not reconcile, so nothing was "
                             "released",
                    "report": refused.report.to_dict()}) from refused


@router.get("/outputs/{output_id}/download")
def download(output_id: int, db: Session = Depends(get_db),
             who: Caller = Depends(caller)) -> FileResponse:
    row = db.get(OutputVersion, output_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such output")
    # The outputs quote the confidential exposure position and policy extract.
    who.require_at_least("reviewer", "downloading an output")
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
    name = paths.file_name(f"{row.kind}", row.version, row.status or "draft")
    return FileResponse(path, media_type=MEDIA.get(path.suffix,
                                                   "application/octet-stream"),
                        filename=f"{row.run_id}_{name}")
