"""Review: conflicts a person resolves, and corrections a person makes.

Nothing here edits an extraction. A decision is a new row that outranks the
reading, and the reading stays exactly as the system produced it. That is
what makes the audit trail answer the question an inspector actually asks,
which is not "what does the system say" but "what did it say before someone
changed it, and who changed it, and why".
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db import get_db
from backend.models.core import (
    CheckStatus,
    ComplianceCheck,
    Conflict,
    ExtractedField,
    FieldDecision,
    Run,
)
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import CheckNoteIn, ConflictOut, DecisionIn, DecisionOut
from backend.services import audit
from backend.services.conflicts import hierarchy

router = APIRouter(prefix="/api/runs/{run_id}", tags=["review"])


def _conflict_out(c: Conflict) -> ConflictOut:
    return ConflictOut(
        id=c.id, field_key=c.field_key, label=c.label,
        candidates=c.candidates or [], suggested_field_id=c.suggested_field_id,
        gap_pct=c.gap_pct, resolved=c.resolved, decision_id=c.decision_id,
        created_at=c.created_at,
        suggested_reason=("the highest-ranked source is suggested; nothing is "
                          "selected until a reviewer chooses"),
    )


def _decision_out(d: FieldDecision) -> DecisionOut:
    return DecisionOut(
        id=d.id, field_key=d.field_key, chosen_field_id=d.chosen_field_id,
        override_value=d.override_value, override_unit=d.override_unit,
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

    decision = _write_decision(db, run.run_id, conflict.field_key, body, who,
                               action="conflict.resolved",
                               subject=conflict.field_key)
    conflict.resolved = True
    conflict.decision_id = decision.id
    db.commit()
    return _conflict_out(conflict)


@router.get("/decisions", response_model=list[DecisionOut])
def list_decisions(run: Run = Depends(get_run),
                   db: Session = Depends(get_db)) -> list[DecisionOut]:
    rows = db.execute(
        select(FieldDecision).where(FieldDecision.run_id == run.run_id)
        .order_by(FieldDecision.decided_at)).scalars().all()
    return [_decision_out(d) for d in rows]


@router.post("/fields/{field_key}/decision", response_model=DecisionOut,
             status_code=status.HTTP_201_CREATED)
def correct_field(field_key: str, body: DecisionIn,
                  run: Run = Depends(get_run), db: Session = Depends(get_db),
                  who: Caller = Depends(caller)) -> DecisionOut:
    """Correct a value, or pick between readings. Never overwrites either."""
    who.require_at_least("reviewer", "correcting a field")
    decision = _write_decision(db, run.run_id, field_key, body, who,
                               action="field.corrected", subject=field_key)
    db.commit()
    return _decision_out(decision)


def _write_decision(db: Session, run_id: str, field_key: str, body: DecisionIn,
                    who: Caller, *, action: str, subject: str) -> FieldDecision:
    if body.chosen_field_id is None and body.override_value is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "a decision must either choose one of the extracted readings or "
            "supply a value of your own. Recording neither would leave the "
            "field in the same state with a rationale attached to nothing.")

    chosen = None
    if body.chosen_field_id is not None:
        chosen = db.get(ExtractedField, body.chosen_field_id)
        if chosen is None or chosen.run_id != run_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND,
                                "no such reading in this run")
        if chosen.field_key != field_key:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"reading {chosen.id} is for {chosen.field_key!r}, not "
                f"{field_key!r}")

    numeric: Decimal | None = None
    if body.override_value is not None:
        try:
            numeric = Decimal(body.override_value.replace(",", "").strip())
        except (InvalidOperation, AttributeError):
            numeric = None            # a text field, such as the issuer's name
        if numeric is not None and body.override_unit is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "a numeric correction must state its unit. A figure without "
                "one cannot be placed on a scale, and guessing the scale is "
                "how a crore becomes a million.")

    # Supersede the field's previous decision rather than deleting it.
    previous = db.execute(
        select(FieldDecision).where(FieldDecision.run_id == run_id,
                                    FieldDecision.field_key == field_key,
                                    FieldDecision.superseded.is_(False))
    ).scalars().all()
    for row in previous:
        row.superseded = True

    reviewer = (body.reviewer or who.name).strip()
    decision = FieldDecision(
        run_id=run_id, field_key=field_key,
        chosen_field_id=body.chosen_field_id,
        override_value=body.override_value,
        override_value_num=float(numeric) if numeric is not None else None,
        override_unit=body.override_unit, rationale=body.rationale.strip(),
        reviewer=reviewer,
    )
    db.add(decision)
    db.flush()

    before = None
    if previous:
        before = previous[-1].override_value or str(previous[-1].chosen_field_id)
    audit.record(
        db, run_id, action, actor=reviewer, actor_kind="human", subject=subject,
        before=before,
        after=(body.override_value
               or (f"reading #{body.chosen_field_id}"
                   if body.chosen_field_id else None)),
        reason=body.rationale.strip(),
        payload={"chosen_field_id": body.chosen_field_id,
                 "override_unit": body.override_unit,
                 "superseded": [p.id for p in previous]},
        commit=False)
    return decision


@router.post("/checks/{rule_id}/note")
def sign_off_check(rule_id: str, body: CheckNoteIn,
                   run: Run = Depends(get_run), db: Session = Depends(get_db),
                   who: Caller = Depends(caller)) -> dict:
    """A reviewer's note against a check that did not reach a pass."""
    who.require_at_least("reviewer", "signing off a policy check")
    reviewer = (body.reviewer or who.name).strip()

    row = db.execute(
        select(ComplianceCheck).where(ComplianceCheck.run_id == run.run_id,
                                      ComplianceCheck.rule_id == rule_id)
        .order_by(ComplianceCheck.id.desc())).scalars().first()
    if row is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"no stored result for {rule_id!r}. Policy results are computed "
            f"from the current appraisal; run the compliance endpoint to "
            f"store them before signing one off.")
    row.reviewer_note = body.reviewer_note.strip()
    audit.record(db, run.run_id, "policy.signed_off", actor=reviewer,
                 actor_kind="human", subject=rule_id,
                 after=row.status.value if isinstance(row.status, CheckStatus)
                 else str(row.status),
                 reason=body.reviewer_note.strip(), commit=False)
    db.commit()
    return {"rule_id": rule_id, "reviewer": reviewer,
            "reviewer_note": row.reviewer_note}
