"""The audit package: one file an inspector can check without this system.

It holds the evidence, the decisions, the sign-offs, the releases and the full
audit chain, each listed in a manifest with its SHA-256. A short script inside
recomputes every hash using nothing but Python's standard library.

The source documents are named by checksum and not copied in. Two of them are
confidential and the rest belong to their publishers; a reader who holds a
copy can confirm it is the same file.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import BASE_DIR
from backend.models.core import (
    AuditEvent,
    Conflict,
    FieldDecision,
    OutputVersion,
    Release,
    Run,
    Signoff,
)
from backend.services import audit, case, release_control
from backend.services.policy.engine import RULES_PATH

VERIFY = '''\
"""Check this package. Needs only Python 3: python verify.py

1. Every file matches the SHA-256 in manifest.json, and none is missing or extra.
2. Every audit event hashes to its recorded value and seals the one before it.
3. The evidence hashes to the version the release names.
"""
import hashlib, json, pathlib, sys

here = pathlib.Path(__file__).resolve().parent
manifest = json.loads((here / "manifest.json").read_text("utf-8"))
problems = []

for name, want in manifest["files"].items():
    path = here / name
    if not path.is_file():
        problems.append("missing: " + name)
    elif hashlib.sha256(path.read_bytes()).hexdigest() != want:
        problems.append("changed: " + name)
known = set(manifest["files"]) | {"manifest.json"}
for path in here.rglob("*"):
    name = path.relative_to(here).as_posix()
    if path.is_file() and name not in known:
        problems.append("not in the manifest: " + name)

def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)

prev = "0" * 64
events = json.loads((here / "audit_chain.json").read_text("utf-8"))
for n, e in enumerate(events, 1):
    made = hashlib.sha256((prev + canonical(e["body"])).encode("utf-8")).hexdigest()
    if e["body"]["seq"] != n or e["prev_hash"] != prev or made != e["entry_hash"]:
        problems.append("audit chain broken at event %d" % n)
        break
    prev = e["entry_hash"]
if len(events) != manifest["audit_events"] or prev != manifest["audit_head"]:
    problems.append("the audit chain does not end where the manifest says")

ev = json.loads((here / "evidence.json").read_text("utf-8"))
made = hashlib.sha256(json.dumps(ev, sort_keys=True, separators=(",", ":"),
                                 ensure_ascii=False).encode("utf-8")).hexdigest()
if made != manifest["evidence_hash"]:
    problems.append("the evidence does not match its recorded version")

print("%d files, %d audit events" % (len(manifest["files"]), len(events)))
print("\\n".join(["FAILED"] + problems) if problems else "VERIFIED: nothing has been altered")
sys.exit(bool(problems))
'''


def _json(value) -> bytes:
    return json.dumps(value, indent=1, default=str, ensure_ascii=False).encode("utf-8")


def _rows(db: Session, model, run_id: str, *omit: str) -> list[dict]:
    rows = db.execute(select(model).where(model.run_id == run_id)
                      .order_by(model.id)).scalars()
    return [{c.name: getattr(r, c.name) for c in model.__table__.columns
             if c.name not in omit} for r in rows]


def build(db: Session, run: Run) -> bytes:
    ap = case.current(db, run)
    ev, ev_hash = release_control.versions(db, run.run_id, ap)
    chain = audit.verify_chain(db, run.run_id)
    events = db.execute(select(AuditEvent).where(AuditEvent.run_id == run.run_id)
                        .order_by(AuditEvent.seq)).scalars().all()
    files: dict[str, bytes] = {
        "verify.py": VERIFY.encode("utf-8"),
        "evidence.json": _json(ev),
        "lineage.json": _json({
            "facts": {k: f.to_dict() for k, f in sorted(ap.facts.items())},
            "metrics": [m.to_dict() for m in ap.metrics.values()],
            "checks": [c.to_dict() for c in ap.checks],
            "withheld": ap.withheld, "not_yet_public": ap.not_yet_public}),
        "documents.json": _json(case.register(db, run.run_id)),
        "decisions.json": _json(_rows(db, FieldDecision, run.run_id)),
        "conflicts.json": _json(_rows(db, Conflict, run.run_id)),
        "signoffs.json": _json(_rows(db, Signoff, run.run_id)),
        "releases.json": _json(_rows(db, Release, run.run_id, "evidence")),
        "audit_chain.json": _json([
            {"body": audit._body(e), "prev_hash": e.prev_hash,
             "entry_hash": e.entry_hash} for e in events]),
        "policy.yaml": Path(RULES_PATH).read_bytes(),
        "field_catalogue.yaml": (
            BASE_DIR / "backend/data/field_catalogue.yaml").read_bytes(),
    }
    newest = db.execute(select(Release).where(
        Release.run_id == run.run_id, Release.status.in_(["approved", "draft"]))
        .order_by(Release.status, Release.id.desc())).scalars().first()
    changed = []
    if newest:
        for out in db.execute(select(OutputVersion).where(
                OutputVersion.release_id == newest.id)).scalars():
            path = Path(out.path)
            body = path.read_bytes() if path.exists() else None
            if body is None or hashlib.sha256(body).hexdigest() != out.checksum_sha256:
                changed.append(path.name)      # say so; do not pass it on as good
            else:
                files[f"outputs/{path.name}"] = body

    manifest = {
        "run_id": run.run_id, "issuer": run.issuer,
        "made_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "decision_date": ap.as_of, "evidence_hash": ev_hash,
        "policy_version": ap.policy_version, "policy_hash": ap.policy_hash,
        "release": release_control.describe(newest) if newest else None,
        "release_matches_current_evidence": bool(
            newest and newest.evidence_hash == ev_hash),
        "outputs_missing_or_altered": changed,
        "audit_events": len(events),
        "audit_head": events[-1].entry_hash if events else audit.GENESIS,
        "audit_chain_when_made": chain.to_dict(),
        "files": {name: hashlib.sha256(body).hexdigest()
                  for name, body in sorted(files.items())},
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", _json(manifest))
        for name, body in sorted(files.items()):
            z.writestr(name, body)
    return buffer.getvalue()
