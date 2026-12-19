"""Calculations, compliance and exceptions.

All three are read from the live appraisal rather than from stored rows, so
a screen can never show a metric computed against inputs that have since
changed. Storing them is a separate, explicit act: the compliance endpoint
writes a snapshot when asked, because a sign-off has to attach to something
that does not move.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.db import get_db
from backend.models.core import CheckStatus, ComplianceCheck, Metric, Run
from backend.routers.deps import Caller, caller, get_run
from backend.schemas.api import CheckOut, ExceptionOut, MetricOut
from backend.services import audit
from backend.services.engine import appraisal as appraisal_mod
from backend.services.engine.appraisal import Appraisal
from backend.services.exposure import read_exposure
from backend.services.output import exception_gen

router = APIRouter(prefix="/api/runs/{run_id}", tags=["analysis"])

_EXPOSURE_DECK = "Capital Market Exposure as on Sep 2026.pptx"


def _exposure():
    """The exposure position, when the bundled summary is present."""
    for candidate in settings.sources_dir.rglob(_EXPOSURE_DECK):
        return read_exposure(candidate)
    return None


def current(db: Session, run: Run) -> Appraisal:
    return appraisal_mod.build(db, run.run_id, issuer=run.issuer,
                               exposure=_exposure(),
                               model_name=run.model_name or "")


@router.get("/metrics", response_model=list[MetricOut])
def list_metrics(run: Run = Depends(get_run),
                 db: Session = Depends(get_db)) -> list[MetricOut]:
    ap = current(db, run)
    return [MetricOut(**m.to_dict()) for m in ap.metrics.values()]


@router.get("/metrics/{key}", response_model=MetricOut)
def read_metric(key: str, run: Run = Depends(get_run),
                db: Session = Depends(get_db)) -> MetricOut:
    ap = current(db, run)
    metric = ap.metric(key)
    if metric is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no metric named {key!r}")
    return MetricOut(**metric.to_dict())


@router.get("/lineage/{key}")
def lineage(key: str, run: Run = Depends(get_run),
            db: Session = Depends(get_db)) -> dict:
    """One metric, walked back to the pages its inputs rest on.

    This is the chain a reviewer follows when they click a number: formula,
    then each input, then the document, page and sentence behind it.
    """
    ap = current(db, run)
    metric = ap.metric(key)
    if metric is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"no metric named {key!r}")

    nodes = []
    for item in metric.inputs:
        fact = ap.fact(item.key)
        nodes.append({
            "key": item.key,
            "value": str(item.value),
            "unit": item.unit,
            "period": item.period,
            "origin": fact.origin if fact else "derived",
            "document_id": None,
            "document": fact.source_doc if fact else "",
            "page": fact.page if fact else None,
            "quote": fact.quote if fact else "",
            "bbox": fact.bbox if fact else None,
            "reviewer": fact.reviewer if fact else "",
            "rationale": fact.rationale if fact else "",
        })

    # attach document ids so the page viewer can be opened directly
    from backend.models.core import Document
    by_name = {d.file_name: d.id for d in
               db.execute(select(Document)).scalars().all()}
    for node in nodes:
        node["document_id"] = by_name.get(node["document"])

    return {
        "key": metric.key, "label": metric.label,
        "value": str(metric.value) if metric.value is not None else None,
        "display": metric.display(), "unit": metric.unit,
        "formula": metric.formula, "status": "computed" if metric.ok else "blocked",
        "blocked_reason": metric.blocked_reason, "inputs": nodes,
    }


@router.get("/checks", response_model=list[CheckOut])
def list_checks(run: Run = Depends(get_run),
                db: Session = Depends(get_db)) -> list[CheckOut]:
    ap = current(db, run)
    stored = {
        row.rule_id: row.reviewer_note
        for row in db.execute(
            select(ComplianceCheck).where(ComplianceCheck.run_id == run.run_id)
        ).scalars().all()
    }
    return [CheckOut(**{**c.to_dict(),
                        "reviewer_note": stored.get(c.rule_id)})
            for c in ap.checks]


@router.post("/checks/snapshot", response_model=list[CheckOut])
def snapshot_checks(run: Run = Depends(get_run), db: Session = Depends(get_db),
                    who: Caller = Depends(caller)) -> list[CheckOut]:
    """Freeze the current results so a reviewer can sign against them."""
    who.require_at_least("reviewer", "storing a compliance snapshot")
    ap = current(db, run)

    for row in db.execute(
        select(ComplianceCheck).where(ComplianceCheck.run_id == run.run_id)
    ).scalars().all():
        db.delete(row)

    for check in ap.checks:
        db.add(ComplianceCheck(
            run_id=run.run_id, rule_id=check.rule_id, rule_name=check.name,
            clause_ref=check.clause, threshold=check.threshold,
            actual=check.actual, status=CheckStatus(check.status),
            headroom=check.headroom, reason=check.reason, inputs=check.inputs,
            policy_version=check.policy_version, policy_hash=check.policy_hash))

    for key, metric in ap.metrics.items():
        db.add(Metric(
            run_id=run.run_id, key=key, label=metric.label,
            result=str(metric.value) if metric.value is not None else None,
            display=metric.display(), unit=metric.unit, period=metric.period,
            formula=metric.formula,
            inputs=[i.to_dict() for i in metric.inputs],
            status="computed" if metric.ok else "blocked",
            exception_reason=metric.blocked_reason))

    audit.record(db, run.run_id, "policy.snapshot", actor=who.name,
                 actor_kind="human",
                 subject=f"{len(ap.checks)} checks, {len(ap.metrics)} metrics",
                 payload={"policy_hash": ap.policy_hash}, commit=False)
    db.commit()
    return [CheckOut(**c.to_dict()) for c in ap.checks]


@router.get("/exceptions", response_model=list[ExceptionOut])
def list_exceptions(run: Run = Depends(get_run),
                    db: Session = Depends(get_db)) -> list[ExceptionOut]:
    found = exception_gen.collect(db, run.run_id, current(db, run))
    return [ExceptionOut(**row.to_dict()) for row in found.rows]


@router.get("/exposure")
def exposure(run: Run = Depends(get_run),
             who: Caller = Depends(caller)) -> dict:
    """The capital market exposure position behind the group-concentration rule."""
    from backend.models.core import Confidentiality
    if not who.may_read(Confidentiality.CONFIDENTIAL):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "the exposure summary is classified confidential; a reviewer role "
            "or above is needed to read it")
    position = _exposure()
    if position is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            "no exposure summary is available to this run")
    return position.to_dict()


@router.get("/scorecard")
def scorecard(run: Run = Depends(get_run),
              db: Session = Depends(get_db)) -> dict:
    """The seven measures the evaluation asks for, computed from live state.

    Deliberately not a stored row. A scorecard read from a snapshot could
    report an accuracy that no longer describes the run it names, which is
    exactly the kind of stale claim the rest of this system refuses to make.
    """
    from backend.services import scorecard as scorecard_mod
    return scorecard_mod.build(db, run.run_id, current(db, run)).to_dict()


@router.get("/gold-set")
def gold_set(run: Run = Depends(get_run), db: Session = Depends(get_db)) -> dict:
    """Field-by-field agreement with the hand annotations.

    The scorecard gives the percentage; this gives the rows behind it, so a
    disputed number can be taken back to the page a person read it from.
    """
    from backend.services.extractor.annotations import load_gold_set, score
    gold = load_gold_set()
    card = score(db, run.run_id)
    rows = []
    for c in card.comparisons:
        entry = gold.get(c.key)
        rows.append({
            "key": c.key,
            "outcome": c.outcome,
            "expected": c.expected,
            "found": c.found,
            "detail": c.detail,
            "annotator": entry.annotator if entry else "",
            "document": entry.document if entry else "",
            "page": entry.page if entry else None,
            "quote": entry.quote if entry else "",
            "note": entry.note if entry else "",
            "absent": bool(entry.absent) if entry else False,
        })
    return {**card.summary(), "annotated_on": gold.annotated_on,
            "version": gold.version, "rows": rows}
