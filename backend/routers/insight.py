"""Decision support around the appraisal.

What was knowable on a date, how much the bank may bid, what to ask, what
happens after allotment, and the package an inspector takes away.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from backend.config import settings
from backend.db import get_db
from backend.models.core import Run
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import MilestonesIn
from backend.services import (
    audit,
    capacity,
    case,
    entities as entity_registry,
    ingest,
    lifecycle,
    package,
    rationale,
    risk,
    semantics,
)

router = APIRouter(prefix="/api/runs/{run_id}", tags=["decision support"])


def _amount(text: str, what: str) -> Decimal:
    try:
        value = Decimal(text.replace(",", ""))
    except InvalidOperation:
        value = Decimal("NaN")
    if not value.is_finite():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"{what} must be a number")
    return value


def _day(text: str) -> str:
    try:
        return date.fromisoformat(text.strip()).isoformat()
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"{text!r} is not a date (use YYYY-MM-DD)") from None


@router.get("/point-in-time")
def point_in_time(dates: str = Query(description="Comma-separated dates"),
                  run: Run = Depends(get_run),
                  db: Session = Depends(get_db)) -> dict:
    """The same case as it stood on each date, and what changed between them."""
    days = sorted({_day(d) for d in dates.split(",") if d.strip()})
    if not 1 <= len(days) <= 4:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "give between one and four dates")
    # Templates and the bank's own papers never supply a figure about the issuer.
    docs = [d for d in case.documents_of(db, run.run_id)
            if d.doc_type not in ingest.NOT_EVIDENCE]
    views, facts = [], []
    for day in days:
        ap = case.current(db, run, as_of=day)
        facts.append({k: f.text or (str(f.value) if f.value is not None else "")
                      for k, f in ap.facts.items()})
        views.append({
            "as_of": day, "facts": len(ap.facts),
            "metrics_computed": sum(1 for m in ap.metrics.values() if m.ok),
            "withheld": ap.withheld, "excluded_fields": ap.not_yet_public,
            "checks": {c.rule_id: c.status for c in ap.checks},
            "documents": [
                {"file_name": d.file_name, "published_on": d.published_on,
                 "basis": d.published_basis, "used": ok, "why_not": why}
                for d in docs
                for ok, why in [case.appraisal_mod.admissible(d, day)]]})
    changes = []
    for i in range(1, len(days)):
        before, after = facts[i - 1], facts[i]
        changes.append({
            "from": days[i - 1], "to": days[i],
            "added": {k: v for k, v in after.items() if k not in before},
            "changed": {k: [before[k], v] for k, v in after.items()
                        if k in before and before[k] != v}})
    return {"decision_date": run.decision_date, "views": views, "changes": changes}


@router.get("/exposure-capacity")
def exposure_capacity(bid_cr: str = Query(default="40"),
                      run: Run = Depends(get_run), db: Session = Depends(get_db),
                      who: Caller = Depends(caller)) -> dict:
    """Test one bid against every limit and name the one that binds."""
    who.require_at_least("reviewer", "reading the bank's exposure capacity")
    return capacity.assess(case.current(db, run), _amount(bid_cr, "the bid"))


@router.get("/entities")
def entities(run: Run = Depends(get_run), db: Session = Depends(get_db)) -> dict:
    """The parties this case can name, for the group concentration cap.

    Naming them is what a document can settle. The exposure to each is in
    the bank's own books, and this says so rather than estimating it.
    """
    return entity_registry.group_exposure_note(case.current(db, run))


@router.get("/risk-flags")
def risk_flags(run: Run = Depends(get_run), db: Session = Depends(get_db)) -> dict:
    flags = risk.assess(case.current(db, run), case.readings(db, run.run_id))
    return {
        "flags": [f.to_dict() for f in flags],
        "raised": sum(1 for f in flags if f.status == "raised"),
        "not_assessed": sum(1 for f in flags if f.status == "not_assessed"),
        "note": "Questions for an analyst. This is not a score and not a "
                "recommendation to subscribe or to avoid."}


@router.get("/explain-figure")
def explain_figure(value: str, field_key: str = Query(default="issue_size"),
                   run: Run = Depends(get_run),
                   db: Session = Depends(get_db)) -> dict:
    """Which definition does a figure quoted elsewhere match, if any?"""
    ap = case.current(db, run)
    found = semantics.explain(_amount(value, "the figure"),
                              semantics.definitions_for(field_key, ap.facts))
    for d in found["definitions"]:
        d["sources"] = [ap.facts[k].citation for k in d["inputs"] if k in ap.facts]
    return found


@router.get("/lifecycle")
def read_lifecycle(on: str | None = None, price: str | None = None,
                   run: Run = Depends(get_run),
                   db: Session = Depends(get_db)) -> dict:
    day = date.fromisoformat(_day(on)) if on else date.today()
    return lifecycle.timeline(case.current(db, run), run.milestones, on=day,
                              price=_amount(price, "the price") if price else None)


@router.put("/lifecycle")
def write_lifecycle(body: MilestonesIn, run: Run = Depends(get_run),
                    db: Session = Depends(get_db),
                    who: Caller = Depends(caller)) -> dict:
    """Record the allotment as it happened, with where it was read."""
    who.require_at_least("reviewer", "recording an allotment")
    reason = rationale.require(body.rationale, "the source of these entries")
    before, run.milestones = run.milestones, lifecycle.check(body.milestones)
    audit.record(db, run.run_id, "case.milestones_set", actor=who.name,
                 actor_kind="human", before=json.dumps(before, sort_keys=True),
                 after=json.dumps(run.milestones, sort_keys=True), reason=reason,
                 payload={"user_id": who.id}, commit=False)
    db.commit()
    return lifecycle.timeline(case.current(db, run), run.milestones, on=date.today())


@router.get("/audit-package")
def audit_package(run: Run = Depends(get_run), db: Session = Depends(get_db),
                  who: Caller = Depends(caller)) -> Response:
    who.require_at_least("reviewer", "taking the audit package")
    audit.record(db, run.run_id, "audit.package_exported", actor=who.name,
                 actor_kind="human", payload={"user_id": who.id})
    return Response(package.build(db, run), media_type="application/zip", headers={
        "Content-Disposition":
            f'attachment; filename="audit_package_{run.run_id}.zip"'})


@router.get("/evaluation")
def evaluation(run: Run = Depends(get_run)) -> dict:
    """The last measured accuracy. Measured offline, never computed here."""
    path = settings.storage_dir / "evaluation" / "latest.json"
    if not path.exists():
        return {"measured": False,
                "note": "Not measured on this machine. Run python -m backend.evaluate"}
    return {"measured": True, **json.loads(path.read_text(encoding="utf-8"))}
