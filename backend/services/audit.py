"""The audit trail: append-only and hash-chained.

Correcting a value adds an event; it does not edit history. Each entry
seals the one before it, so a row cannot be altered or removed later
without breaking every hash that follows. Export the chain and an inspector
can verify it without access to this system.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import AuditEvent, utcnow

#: The first entry in a run seals nothing before it.
GENESIS = "0" * 64


def _canonical(payload: dict) -> str:
    """A stable text form of an event, so the hash does not depend on key order."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def entry_hash(prev_hash: str, body: dict) -> str:
    return hashlib.sha256(f"{prev_hash}{_canonical(body)}".encode("utf-8")).hexdigest()


def _body(ev: AuditEvent) -> dict:
    """The fields a hash covers. Everything a reader would rely on."""
    return {
        "run_id": ev.run_id, "seq": ev.seq, "actor": ev.actor,
        "actor_kind": ev.actor_kind, "action": ev.action, "subject": ev.subject,
        "source_ref": ev.source_ref, "before_value": ev.before_value,
        "after_value": ev.after_value, "reason": ev.reason,
        "payload": ev.payload, "at": _stamp(ev.at),
    }


def _stamp(at: datetime | None) -> str | None:
    """One fixed rendering of a timestamp, whatever the driver returns."""
    if at is None:
        return None
    if at.tzinfo is not None:
        at = at.astimezone(tz=None).replace(tzinfo=None)
    return at.strftime("%Y-%m-%dT%H:%M:%S.%f")


def record(
    db: Session,
    run_id: str,
    action: str,
    *,
    actor: str = "system",
    actor_kind: str = "system",
    subject: str | None = None,
    source_ref: str | None = None,
    before: str | None = None,
    after: str | None = None,
    reason: str | None = None,
    payload: dict | None = None,
    commit: bool = True,
) -> AuditEvent:
    """Append one event and seal it against the previous one."""
    last = db.execute(
        select(AuditEvent).where(AuditEvent.run_id == run_id)
        .order_by(AuditEvent.seq.desc()).limit(1)
    ).scalar_one_or_none()

    ev = AuditEvent(
        run_id=run_id,
        seq=(last.seq + 1) if last else 1,
        actor=actor, actor_kind=actor_kind, action=action, subject=subject,
        source_ref=source_ref, before_value=before, after_value=after,
        reason=reason, payload=payload, at=utcnow(),
        prev_hash=last.entry_hash if last else GENESIS,
        entry_hash="",
    )
    ev.entry_hash = entry_hash(ev.prev_hash, _body(ev))
    db.add(ev)
    if commit:
        db.commit()
    else:
        db.flush()
    return ev


@dataclass
class ChainReport:
    intact: bool
    length: int
    broken_at: int | None = None
    detail: str = ""

    def to_dict(self) -> dict:
        return {"intact": self.intact, "length": self.length,
                "broken_at": self.broken_at, "detail": self.detail}


def verify_chain(db: Session, run_id: str) -> ChainReport:
    """Recompute every hash and confirm the chain holds."""
    events = db.execute(
        select(AuditEvent).where(AuditEvent.run_id == run_id)
        .order_by(AuditEvent.seq)
    ).scalars().all()
    if not events:
        return ChainReport(True, 0, detail="no events recorded for this run")

    expected_prev = GENESIS
    for i, ev in enumerate(events):
        if ev.seq != i + 1:
            return ChainReport(False, len(events), ev.seq,
                               f"sequence jumps to {ev.seq} at position {i + 1}; "
                               f"an event is missing")
        if ev.prev_hash != expected_prev:
            return ChainReport(False, len(events), ev.seq,
                               f"event {ev.seq} does not follow the one before it")
        if entry_hash(ev.prev_hash, _body(ev)) != ev.entry_hash:
            return ChainReport(False, len(events), ev.seq,
                               f"event {ev.seq} has been altered since it was written")
        expected_prev = ev.entry_hash
    return ChainReport(True, len(events),
                       detail=f"{len(events)} events, every hash recomputed and matching")


CSV_COLUMNS = [
    "seq", "at", "actor", "actor_kind", "action", "subject", "source_ref",
    "before_value", "after_value", "reason", "prev_hash", "entry_hash",
]


def export_rows(db: Session, run_id: str) -> list[dict]:
    """The chain as rows, ready for CSV. An inspection reads this, not the app."""
    events = db.execute(
        select(AuditEvent).where(AuditEvent.run_id == run_id)
        .order_by(AuditEvent.seq)
    ).scalars().all()
    return [
        {
            "seq": e.seq,
            "at": _stamp(e.at) or "",
            "actor": e.actor,
            "actor_kind": e.actor_kind,
            "action": e.action,
            "subject": e.subject or "",
            "source_ref": e.source_ref or "",
            "before_value": e.before_value or "",
            "after_value": e.after_value or "",
            "reason": e.reason or "",
            "prev_hash": e.prev_hash,
            "entry_hash": e.entry_hash,
        }
        for e in events
    ]


def count(db: Session, run_id: str) -> int:
    return db.execute(
        select(func.count()).select_from(AuditEvent)
        .where(AuditEvent.run_id == run_id)
    ).scalar_one()
