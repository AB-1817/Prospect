"""Releasing a set of outputs.

A release is the one operation in this system that is allowed to put figures
in front of a person as finished work, so it is the one place where the
checks are not advisory.

The order matters. The working is built and reconciled first, because if the
workbook's own formulas do not reproduce the engine's arithmetic then the
note, which quotes the same figures, is wrong too. Only once the workbook
reconciles are the remaining documents written.

A failed reconciliation is not swallowed and it is not hidden. The version
row is written with the report attached and marked unreconciled, an audit
event records the refusal, and the caller gets an exception. The file stays
on disk because an inspector will want to see what was rejected, but it is
never recorded as a released version.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import settings
from backend.models.core import OutputVersion, Release, Run, User, utcnow
from backend.services import audit, case, claims
from backend.services.engine import appraisal as appraisal_mod
from backend.services.engine.appraisal import Appraisal
from backend.services.exposure import ExposurePosition
from backend.services.output import (
    audit_export,
    exception_gen,
    excel_gen,
    paths,
    reconciler,
    word_gen,
)
from backend.services.output.reconciler import NotReconciled, ReconcileReport


class NothingToRelease(RuntimeError):
    """There is no verified input, so there is nothing to build.

    Kept separate from a failed reconciliation. Both refuse to release, but
    they are different problems: one means the arithmetic in the workbook
    disagrees with the engine, the other means no document has been read yet.
    Reporting the second as the first would send someone looking for a bug in
    the formulas.
    """

    def __init__(self, run_id: str, withheld: dict[str, str]):
        detail = ("No verified reading has reached the appraisal, so there is "
                  "nothing to put in a workbook. Run an extraction pass first.")
        if withheld:
            detail += (f" {len(withheld)} field(s) are withheld because sources "
                       f"disagree and no one has chosen.")
        super().__init__(detail)
        self.run_id = run_id
        self.detail = detail
        self.withheld = dict(withheld)


class EvidenceMoved(RuntimeError):
    """The case changed between the approver's check and the final build."""


@dataclass
class ReleaseResult:
    run_id: str
    appraisal: Appraisal
    exceptions: exception_gen.ExceptionSet
    files: dict[str, str] = field(default_factory=dict)
    versions: dict[str, int] = field(default_factory=dict)
    reconcile: ReconcileReport | None = None
    audit_chain: dict | None = None
    release_id: int | None = None
    release_version: int | None = None
    status: str = "draft"
    evidence_hash: str = ""

    @property
    def ok(self) -> bool:
        return self.reconcile is not None and self.reconcile.ok

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id, "ok": self.ok, "files": dict(self.files),
            "versions": dict(self.versions),
            "reconcile": self.reconcile.to_dict() if self.reconcile else None,
            "audit_chain": self.audit_chain,
            "exceptions": self.exceptions.to_dict(),
            "blocking_exceptions": len(self.exceptions.blocking),
            "issuer": self.appraisal.issuer,
            "policy_version": self.appraisal.policy_version,
            "policy_hash": self.appraisal.policy_hash,
            "release_id": self.release_id,
            "release_version": self.release_version,
            "status": self.status, "evidence_hash": self.evidence_hash,
        }


def _record(db: Session, run_id: str, kind: str, version: int, path: Path,
            *, appraisal: Appraisal, reconciled: bool = True,
            report: dict | None = None,
            release_row: Release | None = None,
            status: str = "draft") -> OutputVersion:
    row = OutputVersion(
        run_id=run_id, kind=kind, version=version, path=str(path),
        checksum_sha256=paths.sha256_file(path),
        policy_hash=appraisal.policy_hash, model_name=appraisal.model_name,
        reconciled=reconciled, reconcile_report=report,
        release_id=release_row.id if release_row else None, status=status,
    )
    db.add(row)
    db.flush()
    return row


def release(db: Session, run_id: str, *, reviewer: str | None = None,
            narrative: dict[str, str] | None = None,
            exposure: ExposurePosition | None = None,
            model_name: str = "",
            documents: list[dict] | None = None,
            user: User | None = None, issuer: str = "",
            approving: Release | None = None,
            approval_note: str = "") -> ReleaseResult:
    """Build, reconcile and record every output for one run.

    Without `approving` this writes a draft. With it, the same files are
    rebuilt from the same evidence and marked final; `release_control` has
    already established that the approver may do this and that nothing is open.
    """
    from backend.services import release_control as control

    reviewer = reviewer or settings.default_reviewer
    if not issuer:
        issuer = db.execute(select(Run.issuer).where(
            Run.run_id == run_id)).scalar_one_or_none() or ""
    ap = appraisal_mod.build(db, run_id, exposure=exposure, issuer=issuer,
                             model_name=model_name)
    # One ledger for the run: the note prints the claims it supports and the
    # exception report lists the sentences it blocked.
    ledger = claims.build(ap, narrative)
    exceptions = exception_gen.collect(db, run_id, ap, ledger)
    ev, ev_hash = control.versions(db, run_id, ap)
    status = "approved" if approving is not None else "draft"
    if documents is None:
        documents = case.register(db, run_id)
    result = ReleaseResult(run_id=run_id, appraisal=ap, exceptions=exceptions,
                           status=status, evidence_hash=ev_hash)
    if approving is not None and (approving.evidence_hash != ev_hash
                                  or approving.policy_hash != ap.policy_hash):
        raise EvidenceMoved("the case changed while it was being approved; "
                            "nothing was released")

    if not ap.facts:
        audit.record(db, run_id, "output.release_refused", actor=reviewer,
                     actor_kind="human", subject="no verified input",
                     reason="nothing has been verified for this run",
                     payload={"withheld": ap.withheld}, commit=True)
        raise NothingToRelease(run_id, ap.withheld)

    audit.record(db, run_id, "output.release_started", actor=reviewer,
                 actor_kind="human",
                 subject=f"{len(ap.facts)} verified inputs",
                 payload={"policy_hash": ap.policy_hash,
                          "open_exceptions": len(exceptions.rows),
                          "blocking": len(exceptions.blocking)},
                 commit=False)

    # Recorded as pending until every file exists and has reconciled. A build
    # that stops half way therefore never leaves an approved release behind.
    number = (db.execute(select(func.max(Release.version)).where(
        Release.run_id == run_id)).scalar() or 0) + 1
    row = Release(
        run_id=run_id, version=number, status="pending", evidence_hash=ev_hash,
        evidence=ev, policy_version=ap.policy_version, policy_hash=ap.policy_hash,
        decision_date=ap.as_of,
        draft_id=approving.id if approving is not None else None,
        created_by=approving.created_by if approving is not None else reviewer,
        created_by_id=(approving.created_by_id if approving is not None
                       else user.id if user else None))
    if approving is not None:
        row.approved_by, row.approved_by_id = reviewer, user.id if user else None
        row.approved_at, row.approval_note = utcnow(), approval_note
    db.add(row)
    db.flush()
    result.release_id, result.release_version = row.id, number
    stamp = {
        "status": status, "release_version": number, "evidence_hash": ev_hash,
        "policy_hash": ap.policy_hash, "decision_date": ap.as_of,
        "created_by": row.created_by, "approved_by": row.approved_by,
        "approved_at": (row.approved_at.strftime("%Y-%m-%d %H:%M UTC")
                        if row.approved_at else None),
        "approval_note": approval_note or None}

    # -- 1. the working, and the gate it has to clear -------------------
    version = paths.next_version(db, run_id, "working")
    target = paths.target(run_id, "working", version, status)
    build = excel_gen.generate(ap, target, version=version, reviewer=reviewer,
                               stamp=stamp)
    report = reconciler.reconcile(target, build.manifest)
    result.reconcile = report
    result.versions["working"] = version
    result.files["working"] = str(target)

    if not report.ok:
        _record(db, run_id, "working", version, target, appraisal=ap,
                release_row=row, status="refused",
                reconciled=False, report=report.to_dict())
        row.status = "refused"
        audit.record(db, run_id, "output.release_refused", actor="system",
                     subject=f"IPO Working v{version}",
                     reason=report.summary(), payload=report.to_dict(),
                     commit=True)
        raise NotReconciled(report)

    _record(db, run_id, "working", version, target, appraisal=ap,
            release_row=row, status=status,
            reconciled=True, report=report.to_dict())
    audit.record(db, run_id, "output.generated", actor="system",
                 subject=f"IPO Working v{version}",
                 source_ref=str(target), reason=report.summary(),
                 payload={"formulas_checked": report.checked},
                 commit=False)

    # -- 2. the note ----------------------------------------------------
    version = paths.next_version(db, run_id, "ic_note")
    target = paths.target(run_id, "ic_note", version, status)
    word_gen.generate(ap, target, version=version, narrative=narrative,
                      ledger=ledger,
                      exception_counts=exceptions.counts,
                      documents=documents, reviewer=reviewer, stamp=stamp)
    _record(db, run_id, "ic_note", version, target, appraisal=ap,
            release_row=row, status=status)
    result.versions["ic_note"] = version
    result.files["ic_note"] = str(target)
    audit.record(db, run_id, "output.generated", actor="system",
                 subject=f"IC Note v{version}", source_ref=str(target),
                 reason="recommendation section left empty for the committee",
                 commit=False)

    # -- 3. the exception report ----------------------------------------
    version = paths.next_version(db, run_id, "exceptions")
    target = paths.target(run_id, "exceptions", version, status)
    exception_gen.generate(exceptions, ap, target, version=version,
                           stamp=stamp)
    _record(db, run_id, "exceptions", version, target, appraisal=ap,
            release_row=row, status=status)
    result.versions["exceptions"] = version
    result.files["exceptions"] = str(target)
    audit.record(db, run_id, "output.generated", actor="system",
                 subject=f"Exception Report v{version}", source_ref=str(target),
                 reason=f"{len(exceptions.rows)} open item(s), "
                        f"{len(exceptions.blocking)} of them blocking",
                 commit=False)

    row.status = status
    audit.record(db, run_id,
                 "release.approved" if status == "approved" else "release.drafted",
                 actor=reviewer, actor_kind="human", subject=f"Release v{number}",
                 after=status, reason=approval_note or None,
                 payload={k: v for k, v in stamp.items() if v is not None},
                 commit=False)

    # -- 4. the audit trail, written last so it contains the rest --------
    version = paths.next_version(db, run_id, "audit")
    target = paths.target(run_id, "audit", version, status)
    chain = audit_export.generate(db, run_id, target)
    _record(db, run_id, "audit", version, target, appraisal=ap,
            release_row=row, status=status, report=chain)
    db.commit()
    result.versions["audit"] = version
    result.files["audit"] = str(target)
    result.audit_chain = chain

    return result
