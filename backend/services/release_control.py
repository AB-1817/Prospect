"""What stands between a draft and a final, approved release.

A draft may be generated at any time; it is a working paper and says so on
its face. A final release is a different act. It needs a person whose role is
to approve, who did not prepare the case, and it needs every blocking item
closed on the same evidence and the same policy file the draft was built from.

The evidence version is a hash over everything the figures rest on: each fact
with its page, sentence and document checksum, each decision, the decision
date and the exposure position. Change any of them and earlier sign-offs and
the draft no longer match, so neither can be approved.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.core import FieldDecision, Release, Run, Signoff, User
from backend.services import audit, case
from backend.services.engine.appraisal import Appraisal
from backend.services.output import exception_gen

APPROVER = "approver"


@dataclass
class Blocker:
    kind: str
    key: str
    title: str
    detail: str
    #: Can a reviewer's recorded sign-off close it, or must it be fixed?
    can_sign_off: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class ReleaseBlocked(RuntimeError):
    def __init__(self, blockers: list[Blocker]):
        super().__init__(f"{len(blockers)} item(s) stand between this draft and "
                         f"a final release")
        self.blockers = blockers


class NotPermitted(RuntimeError):
    """The wrong person is approving."""


def evidence(ap: Appraisal, documents: list[dict]) -> dict:
    """Everything the figures rest on, in a form that hashes the same twice."""
    return {
        "as_of": ap.as_of,
        "documents": sorted(d["checksum_sha256"] for d in documents),
        "facts": [
            {"key": f.key, "value": str(f.value) if f.value is not None else None,
             "text": f.text, "unit": f.unit, "period": f.period,
             "document": f.checksum, "page": f.page, "quote": f.quote,
             "origin": f.origin, "reviewer": f.reviewer, "rationale": f.rationale}
            for _, f in sorted(ap.facts.items())],
        "withheld": sorted(ap.withheld),
        "exposure": ap.exposure.to_dict() if ap.exposure else None,
    }


def evidence_hash(ev: dict) -> str:
    return hashlib.sha256(json.dumps(
        ev, sort_keys=True, separators=(",", ":"), default=str,
        ensure_ascii=False).encode("utf-8")).hexdigest()


def versions(db: Session, run_id: str, ap: Appraisal) -> tuple[dict, str]:
    ev = evidence(ap, case.register(db, run_id))
    return ev, evidence_hash(ev)


# --------------------------------------------------------------- sign-offs

def exception_key(row: exception_gen.Row) -> str:
    return f"{row.category}|{row.subject}"[:320]


def current_signoffs(db: Session, run_id: str, ev_hash: str,
                     policy_hash: str) -> dict[tuple[str, str], Signoff]:
    """Sign-offs given against exactly this evidence and this policy."""
    rows = db.execute(select(Signoff).where(
        Signoff.run_id == run_id, Signoff.evidence_hash == ev_hash,
        Signoff.policy_hash == policy_hash).order_by(Signoff.id)).scalars().all()
    return {(r.kind, r.item_key): r for r in rows}


def sign_off(db: Session, run: Run, ap: Appraisal, *, kind: str, item_key: str,
             rationale: str, user: User) -> Signoff:
    """Accept one open item, against the evidence as it stands now."""
    _, ev_hash = versions(db, run.run_id, ap)
    if kind == "check":
        check = next((c for c in ap.checks if c.rule_id == item_key), None)
        if check is None:
            raise LookupError(f"no policy check named {item_key!r}")
        refused = {
            "pass": "this check passed; there is nothing to sign off",
            "fail": "a failed policy check cannot be signed off. The limit is "
                    "the policy's, not the reviewer's to waive",
            "blocked": "this check has no result yet, so there is nothing to "
                       "accept. Supply the missing input",
        }.get(check.status)
        if refused:
            raise ValueError(refused)
        seen = check.status
    else:
        found = exception_gen.collect(db, run.run_id, ap)
        item = next((r for r in found.rows if exception_key(r) == item_key), None)
        if item is None:
            raise LookupError("no open exception with that key")
        if item.category in ("conflict", "policy_open"):
            raise ValueError(
                "a conflict is closed by choosing, and a policy check by its own "
                "sign-off; neither can be accepted as a known gap")
        seen = item.severity
    row = Signoff(run_id=run.run_id, kind=kind, item_key=item_key,
                  status_seen=seen, rationale=rationale, evidence_hash=ev_hash,
                  policy_hash=ap.policy_hash, user_id=user.id,
                  reviewer=user.display_name)
    db.add(row)
    audit.record(db, run.run_id,
                 "policy.signed_off" if kind == "check" else "exception.accepted",
                 actor=user.display_name, actor_kind="human",
                 subject=item_key[:256], after=seen, reason=rationale,
                 payload={"evidence_hash": ev_hash, "policy_hash": ap.policy_hash,
                          "user_id": user.id}, commit=False)
    db.commit()
    return row


# --------------------------------------------------------------- readiness

def latest_draft(db: Session, run_id: str) -> Release | None:
    return db.execute(select(Release).where(
        Release.run_id == run_id, Release.status == "draft")
        .order_by(Release.id.desc()).limit(1)).scalar_one_or_none()


def blockers(db: Session, run: Run, ap: Appraisal, ev_hash: str,
             draft: Release | None) -> list[Blocker]:
    out: list[Blocker] = []
    if draft is None:
        out.append(Blocker("draft", "draft", "No draft exists",
                           "Generate and read a draft before asking for approval."))
    else:
        if draft.evidence_hash != ev_hash:
            out.append(Blocker(
                "stale", "evidence", "The evidence has changed since the draft",
                f"Draft v{draft.version} was built on evidence "
                f"{draft.evidence_hash[:12]}; the case now stands at "
                f"{ev_hash[:12]}. Generate a new draft."))
        if draft.policy_hash != ap.policy_hash:
            out.append(Blocker(
                "stale", "policy", "The policy has changed since the draft",
                f"Draft v{draft.version} used policy {draft.policy_hash}; the "
                f"file in force is {ap.policy_hash}. Generate a new draft."))

    chain = audit.verify_chain(db, run.run_id)
    if not chain.intact:
        out.append(Blocker("audit", "chain", "The audit trail is broken",
                           chain.detail))

    for key, why in sorted(ap.withheld.items()):
        out.append(Blocker("conflict", key, f"Open conflict: {key}", why))

    signed = current_signoffs(db, run.run_id, ev_hash, ap.policy_hash)
    for c in ap.checks:
        if c.status == "pass":
            continue
        waivable = c.status in ("conditional", "manual_review")
        if waivable and ("check", c.rule_id) in signed:
            continue
        out.append(Blocker("check", c.rule_id, f"{c.name} [{c.status}]",
                           c.reason, can_sign_off=waivable))

    for row in exception_gen.collect(db, run.run_id, ap).blocking:
        if row.category in ("conflict", "policy_open"):
            continue                       # already listed above
        key = exception_key(row)
        if ("exception", key) not in signed:
            out.append(Blocker("exception", key, row.subject, row.detail,
                               can_sign_off=True))
    return out


def preparers(db: Session, run_id: str, draft: Release | None) -> dict[int, str]:
    """Everyone whose work the approver would be approving."""
    who: dict[int, str] = {}
    for d in db.execute(select(FieldDecision).where(
            FieldDecision.run_id == run_id)).scalars():
        if d.user_id:
            who[d.user_id] = "recorded a decision in this case"
    for s in db.execute(select(Signoff).where(Signoff.run_id == run_id)).scalars():
        who[s.user_id] = "signed off an item in this case"
    if draft is not None and draft.created_by_id:
        who[draft.created_by_id] = "generated the draft"
    return who


def _barred(db: Session, run_id: str, draft: Release | None,
            user: User) -> str | None:
    if user.role != APPROVER:
        return (f"only an account with the approver role can approve a release; "
                f"you are signed in as {user.role}")
    did = preparers(db, run_id, draft).get(user.id)
    if did:
        return (f"you {did}. The person who approves a release must not be one "
                f"of the people who prepared it")
    return None


def readiness(db: Session, run: Run, user: User) -> dict:
    ap = case.current(db, run)
    _, ev_hash = versions(db, run.run_id, ap)
    draft = latest_draft(db, run.run_id)
    found = blockers(db, run, ap, ev_hash, draft)
    signed = current_signoffs(db, run.run_id, ev_hash, ap.policy_hash)
    every = db.execute(select(Signoff).where(Signoff.run_id == run.run_id)
                       .order_by(Signoff.id)).scalars().all()
    barred = _barred(db, run.run_id, draft, user)
    return {
        "ready": not found, "blockers": [b.to_dict() for b in found],
        "evidence_hash": ev_hash, "policy_hash": ap.policy_hash,
        "policy_version": ap.policy_version, "decision_date": ap.as_of,
        "draft": describe(draft) if draft else None,
        "signoffs": [{"kind": s.kind, "item_key": s.item_key,
                      "status_seen": s.status_seen, "rationale": s.rationale,
                      "reviewer": s.reviewer, "created_at": s.created_at,
                      "current": signed.get((s.kind, s.item_key)) is s}
                     for s in every],
        "you_may_approve": barred is None, "why_not": barred,
    }


def describe(r: Release) -> dict:
    return {"id": r.id, "version": r.version, "status": r.status,
            "evidence_hash": r.evidence_hash, "policy_hash": r.policy_hash,
            "policy_version": r.policy_version, "decision_date": r.decision_date,
            "created_by": r.created_by, "created_at": r.created_at,
            "approved_by": r.approved_by, "approved_at": r.approved_at,
            "approval_note": r.approval_note, "draft_id": r.draft_id}


def approve(db: Session, run: Run, draft_id: int, *, user: User, note: str):
    """Turn the current draft into the final release, or refuse with reasons."""
    from backend.services.output import release as release_mod

    def refuse(reason: str, payload: dict) -> None:
        audit.record(db, run.run_id, "release.approval_refused",
                     actor=user.display_name, actor_kind="human",
                     subject=f"draft {draft_id}", reason=reason,
                     payload={"user_id": user.id, "role": user.role, **payload})

    draft = latest_draft(db, run.run_id)
    barred = _barred(db, run.run_id, draft, user)
    if barred:
        refuse(barred, {})
        raise NotPermitted(barred)
    ap = case.current(db, run)
    _, ev_hash = versions(db, run.run_id, ap)
    found = blockers(db, run, ap, ev_hash, draft)
    if draft is not None and draft.id != draft_id:
        found.insert(0, Blocker(
            "stale", "draft", "This is not the current draft",
            f"You asked to approve draft id {draft_id}; the current one is "
            f"{draft.id}."))
    if found:
        refuse(f"{len(found)} blocking item(s) open",
               {"blockers": [f"{b.kind}:{b.key}" for b in found],
                "evidence_hash": ev_hash})
        raise ReleaseBlocked(found)
    return release_mod.release(
        db, run.run_id, reviewer=user.display_name, exposure=ap.exposure,
        model_name=run.model_name or "", user=user, issuer=run.issuer,
        approving=draft, approval_note=note)
