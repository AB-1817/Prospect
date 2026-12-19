"""Runs: one appraisal of one issuer."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import (
    AuditEvent,
    Conflict,
    Document,
    ExtractedField,
    Run,
    VerificationStatus,
)
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import ChainOut, RunCreate, RunOut, RunSummary
from backend.services import audit
from backend.services.engine import appraisal as appraisal_mod
from backend.services.output import exception_gen
from backend.services.policy.engine import load_policy

router = APIRouter(prefix="/api/runs", tags=["runs"])


def _counts(db: Session, run_id: str) -> dict:
    return {
        "documents": db.execute(
            select(func.count()).select_from(Document)).scalar_one(),
        "verified_fields": db.execute(
            select(func.count()).select_from(ExtractedField).where(
                ExtractedField.run_id == run_id,
                ExtractedField.status == VerificationStatus.VERIFIED)
        ).scalar_one(),
        "open_conflicts": db.execute(
            select(func.count()).select_from(Conflict).where(
                Conflict.run_id == run_id, Conflict.resolved.is_(False))
        ).scalar_one(),
        "audit_events": audit.count(db, run_id),
    }


def _out(db: Session, run: Run) -> RunOut:
    return RunOut(run_id=run.run_id, issuer=run.issuer, stage=run.stage,
                  model_name=run.model_name, policy_hash=run.policy_hash,
                  created_at=run.created_at, **_counts(db, run.run_id))


@router.post("", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def create_run(body: RunCreate, db: Session = Depends(get_db),
               who: Caller = Depends(caller)) -> RunOut:
    run_id = body.run_id or f"run-{uuid.uuid4().hex[:12]}"
    if db.execute(select(Run).where(Run.run_id == run_id)).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"a run named {run_id!r} already exists")
    policy = load_policy()
    run = Run(run_id=run_id, issuer=body.issuer, stage="documents",
              policy_hash=policy.hash)
    db.add(run)
    db.flush()
    audit.record(db, run_id, "run.created", actor=who.name, actor_kind="human",
                 subject=body.issuer,
                 payload={"policy_version": policy.version,
                          "policy_hash": policy.hash})
    db.commit()
    return _out(db, run)


@router.get("", response_model=list[RunOut])
def list_runs(db: Session = Depends(get_db)) -> list[RunOut]:
    runs = db.execute(select(Run).order_by(Run.created_at.desc())).scalars().all()
    return [_out(db, r) for r in runs]


@router.get("/{run_id}", response_model=RunOut)
def read_run(run: Run = Depends(get_run),
             db: Session = Depends(get_db)) -> RunOut:
    return _out(db, run)


@router.get("/{run_id}/summary", response_model=RunSummary)
def summary(run: Run = Depends(get_run),
            db: Session = Depends(get_db)) -> RunSummary:
    """Everything the workspace header needs, in one call."""
    ap = appraisal_mod.build(db, run.run_id, issuer=run.issuer,
                             model_name=run.model_name or "")
    found = exception_gen.collect(db, run.run_id, ap)
    chain = audit.verify_chain(db, run.run_id)

    by_status: dict[str, int] = {}
    for check in ap.checks:
        by_status[check.status] = by_status.get(check.status, 0) + 1

    return RunSummary(
        run=_out(db, run), issuer=ap.issuer or run.issuer,
        policy_version=ap.policy_version, policy_hash=ap.policy_hash,
        model_name=ap.model_name or "",
        facts=len(ap.facts), withheld=ap.withheld,
        metrics_computed=sum(1 for m in ap.metrics.values() if m.ok),
        metrics_blocked=len(ap.blocked_metrics),
        checks=by_status, exceptions=found.counts,
        blocking_exceptions=len(found.blocking),
        chain=ChainOut(**chain.to_dict()),
    )
