"""Review: conflicts a person resolves, and corrections a person makes.

Nothing here edits an extraction. A decision is a new row that outranks the
reading, and the reading stays exactly as the system produced it. That is
what makes the audit trail answer the question an inspector actually asks,
which is not "what does the system say" but "what did it say before someone
changed it, and who changed it, and why".
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import Conflict, Document, FieldDecision, Run
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import ConflictOut, DecisionIn, DecisionOut, SignoffIn
from backend.services import case, decisions, rationale, release_control
from backend.services.conflicts import hierarchy

router = APIRouter(prefix="/api/runs/{run_id}", tags=["review"])


def _conflict_out(c: Conflict) -> ConflictOut:
    return ConflictOut(
        id=c.id, field_key=c.field_key, label=c.label,
        candidates=c.candidates or [], suggested_field_id=c.suggested_field_id,
        gap_pct=c.gap_pct, resolved=c.resolved, decision_id=c.decision_id,
        reopened=c.reopened or 0, created_at=c.created_at,
        suggested_reason=("the highest-ranked source is suggested; nothing is "
                          "selected until a reviewer chooses"),
    )


def _decision_out(db: Session, d: FieldDecision) -> DecisionOut:
    doc = (db.get(Document, d.evidence_document_id)
           if d.evidence_document_id else None)
    return DecisionOut(
        id=d.id, field_key=d.field_key, chosen_field_id=d.chosen_field_id,
        override_value=d.override_value, override_unit=d.override_unit,
        canonical_value=d.canonical_text, superseded=d.superseded,
        evidence_document=doc.file_name if doc else None,
        evidence_document_id=d.evidence_document_id,
        evidence_page=d.evidence_page, evidence_quote=d.evidence_quote,
        rationale=d.rationale, reviewer=d.reviewer, decided_at=d.decided_at)


@router.get("/conflicts", response_model=list[ConflictOut])
def list_conflicts(run: Run = Depends(get_run),
                   db: Session = Depends(get_db)) -> list[ConflictOut]:
    rows = db.execute(
        select(Conflict).where(Conflict.run_id == run.run_id)
        .order_by(Conflict.resolved, Conflict.id)).scalars().all()
    return [_conflict_out(c) for c in rows]


@router.get("/source-hierarchy")
def source_hierarchy() -> list[dict]:
    """The ranking a reviewer is weighing a conflict against."""
    return [{"rank": rank, "description": text} for rank, text in hierarchy()]


@router.post("/conflicts/{conflict_id}/resolve", response_model=ConflictOut)
def resolve_conflict(conflict_id: int, body: DecisionIn,
                     run: Run = Depends(get_run),
                     db: Session = Depends(get_db),
                     who: Caller = Depends(caller)) -> ConflictOut:
    who.require_at_least("reviewer", "resolving a conflict")
    conflict = db.get(Conflict, conflict_id)
    if conflict is None or conflict.run_id != run.run_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no such conflict")
    if conflict.resolved:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "this conflict is already resolved. Record a correction against "
            "the field instead, so the earlier decision stays visible.")
    _decide(db, run, conflict.field_key, body, who, conflict)
    return _conflict_out(conflict)


@router.get("/decisions", response_model=list[DecisionOut])
def list_decisions(run: Run = Depends(get_run),
                   db: Session = Depends(get_db)) -> list[DecisionOut]:
    rows = db.execute(
        select(FieldDecision).where(FieldDecision.run_id == run.run_id)
        .order_by(FieldDecision.decided_at, FieldDecision.id)).scalars().all()
    return [_decision_out(db, d) for d in rows]


@router.post("/fields/{field_key}/decision", response_model=DecisionOut,
             status_code=status.HTTP_201_CREATED)
def correct_field(field_key: str, body: DecisionIn,
                  run: Run = Depends(get_run), db: Session = Depends(get_db),
                  who: Caller = Depends(caller)) -> DecisionOut:
    """Correct a value, or pick between readings. Never overwrites either."""
    who.require_at_least("reviewer", "correcting a field")
    return _decision_out(db, _decide(db, run, field_key, body, who))


def _decide(db: Session, run: Run, field_key: str, body: DecisionIn,
            who: Caller, conflict: Conflict | None = None) -> FieldDecision:
    ev = None
    if body.evidence is not None:
        doc = db.get(Document, body.evidence.document_id)
        if doc is not None:
            who.require_read(doc)
        ev = decisions.Evidence(**body.evidence.model_dump())
    try:
        decision = decisions.decide(
            db, run, field_key, user=who.user, reason=body.rationale,
            chosen_field_id=body.chosen_field_id, value=body.override_value,
            unit=body.override_unit, evidence=ev, conflict=conflict)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    db.commit()
    return decision


@router.post("/signoffs", status_code=status.HTTP_201_CREATED)
def sign_off(body: SignoffIn, run: Run = Depends(get_run),
             db: Session = Depends(get_db),
             who: Caller = Depends(caller)) -> dict:
    """Accept one open check or exception, against the evidence as it stands."""
    who.require_at_least("reviewer", "signing off an open item")
    try:
        row = release_control.sign_off(
            db, run, case.current(db, run), kind=body.kind,
            item_key=body.item_key, user=who.user,
            rationale=rationale.require(body.rationale))
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return {"id": row.id, "kind": row.kind, "item_key": row.item_key,
            "reviewer": row.reviewer, "evidence_hash": row.evidence_hash,
            "policy_hash": row.policy_hash}
