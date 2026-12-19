"""A person's decision about one field, held to the same standard as a reading.

Choosing means choosing a reading that passed the gate, from a document in
this case that was public on the decision date. Correcting means pointing at
the page: the corrected value goes through the same gate a model's answer
does, and one the page does not support is refused whoever offers it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models.core import (
    Conflict,
    Document,
    ExtractedField,
    FieldDecision,
    Run,
    User,
    VerificationStatus,
)
from backend.services import audit, rationale
from backend.services.engine.appraisal import admissible
from backend.services.extractor.contract import Extraction
from backend.services.extractor.field_catalogue import load_catalogue
from backend.services.extractor.verifier import GateResult, verify
from backend.services.ingest import belongs


class Refused(ValueError):
    """The decision cannot be recorded, with the reason a person can act on."""


@dataclass
class Evidence:
    document_id: int
    page: int
    quote: str


def check_correction(db: Session, run: Run, field_key: str, value: str,
                     unit: str | None, ev: Evidence) -> tuple[Document, GateResult]:
    """Put a reviewer's value through the gate against the page they cite."""
    from backend.services.parser.pdf_parser import (
        build_page_labels,
        invert_labels,
        load,
    )

    spec = load_catalogue().by_key(field_key)
    if spec is None:
        raise Refused(f"{field_key!r} is not a field this appraisal uses")
    doc = db.get(Document, ev.document_id)
    if doc is None or not belongs(db, run.run_id, doc.id):
        raise Refused("the cited document is not part of this case")
    ok, why = admissible(doc, run.decision_date)
    if not ok:
        raise Refused(why)
    if not doc.stored_path.lower().endswith(".pdf"):
        raise Refused(f"{doc.file_name} is not a PDF, so its page cannot be checked")
    if spec.is_numeric:
        try:
            Decimal(_plain(value))
        except (InvalidOperation, ValueError):
            raise Refused(f"{spec.label} is a number; {value!r} is not one") from None
        if not unit:
            raise Refused(
                "a numeric correction must state its unit. A figure without one "
                "cannot be placed on a scale, and guessing the scale is how a "
                "crore becomes a million.")

    parsed = load(doc.stored_path)
    labels = build_page_labels(parsed)
    claim = Extraction(found=True, value=value.strip(), unit=unit,
                       period=spec.period, page=ev.page, quote=ev.quote,
                       confidence=1.0)
    gate = verify(spec, claim, parsed, list(range(1, parsed.page_count + 1)),
                  labels, invert_labels(labels))
    if not gate.passed:
        raise Refused(f"page {ev.page} of {doc.file_name} does not support "
                      f"{value} as {spec.label}: {gate.reason}")
    return doc, gate


def _plain(value: str) -> str:
    s = re.sub(r"[,\s\u20b9]", "", value)
    return f"-{s[1:-1]}" if s.startswith("(") and s.endswith(")") else s


def decide(db: Session, run: Run, field_key: str, *, user: User, reason: str,
           chosen_field_id: int | None = None, value: str | None = None,
           unit: str | None = None, evidence: Evidence | None = None,
           conflict: Conflict | None = None) -> FieldDecision:
    """Record one decision. The caller commits."""
    reason = rationale.require(reason)
    if (chosen_field_id is None) == (value is None):
        raise Refused("a decision either chooses one of the verified readings or "
                      "supplies a corrected value, and exactly one of the two")

    chosen = doc = gate = None
    if chosen_field_id is not None:
        chosen = db.get(ExtractedField, chosen_field_id)
        if chosen is None or chosen.run_id != run.run_id:
            raise LookupError("no such reading in this run")
        if chosen.field_key != field_key:
            raise Refused(f"reading {chosen.id} is for {chosen.field_key!r}, not "
                          f"{field_key!r}")
        if chosen.status != VerificationStatus.VERIFIED:
            raise Refused("that reading did not pass verification, so it cannot "
                          "be chosen. Correct the field with a page that supports it")
        if conflict is not None and chosen.id not in {
                c.get("field_id") for c in conflict.candidates or []}:
            raise Refused("that reading is not one of this conflict's candidates")
        source = db.get(Document, chosen.document_id) if chosen.document_id else None
        ok, why = admissible(source, run.decision_date)
        if not ok:
            raise Refused(why)
    else:
        if evidence is None:
            raise Refused(
                "a correction needs its evidence: the document, the page and the "
                "sentence or table row that states the value")
        doc, gate = check_correction(db, run, field_key, value, unit, evidence)

    previous = db.execute(select(FieldDecision).where(
        FieldDecision.run_id == run.run_id, FieldDecision.field_key == field_key,
        FieldDecision.superseded.is_(False)).order_by(FieldDecision.id)
    ).scalars().all()
    for row in previous:
        row.superseded = True

    canonical = gate.canonical_value if gate else None
    decision = FieldDecision(
        run_id=run.run_id, field_key=field_key, chosen_field_id=chosen_field_id,
        override_value=value.strip() if value is not None else None,
        override_value_num=float(canonical) if canonical is not None else None,
        override_unit=(gate.canonical_unit or unit) if gate else None,
        canonical_text=format(canonical, "f") if canonical is not None else None,
        evidence_document_id=doc.id if doc else None,
        evidence_page=gate.printed_page if gate else None,
        evidence_quote=evidence.quote.strip() if gate else None,
        evidence_bbox=gate.bbox if gate else None,
        evidence_report=gate.to_dict() if gate else None,
        rationale=reason, reviewer=user.display_name, user_id=user.id)
    db.add(decision)
    db.flush()

    # Deciding the field answers its open conflict, whichever screen it came from.
    for row in db.execute(select(Conflict).where(
            Conflict.run_id == run.run_id, Conflict.field_key == field_key,
            Conflict.resolved.is_(False))).scalars():
        row.resolved, row.decision_id = True, decision.id
        conflict = conflict or row

    def shown(d: FieldDecision) -> str:
        return d.override_value or f"reading #{d.chosen_field_id}"

    audit.record(
        db, run.run_id, "conflict.resolved" if conflict else "field.corrected",
        actor=user.display_name, actor_kind="human", subject=field_key,
        source_ref=f"{doc.doc_id} p.{gate.printed_page}" if doc else None,
        before=shown(previous[-1]) if previous else None, after=shown(decision),
        reason=reason,
        payload={"user_id": user.id, "chosen_field_id": chosen_field_id,
                 "unit": decision.override_unit,
                 "evidence_document": doc.checksum_sha256 if doc else None,
                 "quote": decision.evidence_quote,
                 "superseded": [p.id for p in previous]}, commit=False)
    return decision
