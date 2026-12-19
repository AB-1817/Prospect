"""Source hierarchy and conflict detection.

When two documents give different values for the same field, the system
records both and selects neither. It marks the higher-ranked source as
suggested, because the hierarchy says which document ordinarily governs, but
suggesting is not choosing: nothing moves until a person picks a value and
says why.

Silently taking the better-ranked figure would produce a clean-looking
number that hides a disagreement. That is worse than no automation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from backend.models import SOURCE_RANK, DocumentType

#: Exact by default.
#:
#: These are printed figures, not measurements. If the prospectus says
#: 852.18 crore and a portal says 852.09 crore, the two documents disagree,
#: and a gap of nine lakh rupees is not a rounding artefact to be swallowed.
#: A tolerance here would decide on the analyst's behalf which differences
#: are worth seeing, which is the one thing this system must not do.
#:
#: Callers may pass a tolerance for genuinely derived quantities - a
#: percentage two portals each rounded to two places - but the default is
#: that any difference between two sources is a difference.
DEFAULT_TOLERANCE = Decimal("0")

#: Guards against representation noise only: 852.18 and 852.180 are one
#: number. Nothing a reader could see is hidden by this.
ABSOLUTE_FLOOR = Decimal("0")


@dataclass
class Candidate:
    field_id: int | None
    field_key: str
    value: str
    canonical_value: Decimal | None
    unit: str | None
    doc_type: DocumentType
    doc_name: str
    page: int | None
    quote: str = ""

    @property
    def rank(self) -> int:
        return SOURCE_RANK.get(self.doc_type, 9)

    def to_dict(self) -> dict:
        return {
            "field_id": self.field_id, "field_key": self.field_key,
            "value": self.value,
            "canonical_value": str(self.canonical_value) if self.canonical_value is not None else None,
            "unit": self.unit, "doc_type": self.doc_type.value,
            "doc_name": self.doc_name, "page": self.page,
            "quote": self.quote[:300], "rank": self.rank,
        }


@dataclass
class ConflictFound:
    field_key: str
    label: str
    candidates: list[Candidate]
    gap_pct: Decimal | None
    suggested_field_id: int | None
    suggested_reason: str
    #: Always false on creation. Only a person resolves a conflict.
    resolved: bool = field(default=False, init=False)

    def to_dict(self) -> dict:
        return {
            "field_key": self.field_key, "label": self.label,
            "candidates": [c.to_dict() for c in self.candidates],
            "gap_pct": float(self.gap_pct) if self.gap_pct is not None else None,
            "suggested_field_id": self.suggested_field_id,
            "suggested_reason": self.suggested_reason,
            "resolved": self.resolved,
        }


def _comparable(c: Candidate) -> Decimal | None:
    if c.canonical_value is not None:
        return c.canonical_value
    try:
        return Decimal(str(c.value).replace(",", "").strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None


def disagree(a: Candidate, b: Candidate,
             tolerance: Decimal = DEFAULT_TOLERANCE) -> tuple[bool, Decimal | None]:
    """Do two candidates genuinely differ?"""
    x, y = _comparable(a), _comparable(b)
    if x is None or y is None:
        same = str(a.value).strip().lower() == str(b.value).strip().lower()
        return (not same), None
    if a.unit and b.unit and a.unit != b.unit:
        return True, None            # different scales: a human decides
    gap_abs = abs(x - y)
    if gap_abs == 0:
        return False, Decimal(0)
    base = max(abs(x), abs(y))
    gap = gap_abs / base if base else Decimal(0)
    if tolerance > 0 and gap <= tolerance:
        return False, gap * Decimal(100)
    return True, gap * Decimal(100)


def detect(
    field_key: str,
    label: str,
    candidates: list[Candidate],
    tolerance: Decimal = DEFAULT_TOLERANCE,
) -> ConflictFound | None:
    """Raise a conflict if any two candidates for one field disagree."""
    real = [c for c in candidates if c.value not in (None, "")]
    if len(real) < 2:
        return None

    worst: Decimal | None = None
    found = False
    for i, a in enumerate(real):
        for b in real[i + 1:]:
            differs, gap = disagree(a, b, tolerance)
            if differs:
                found = True
                if gap is not None and (worst is None or gap > worst):
                    worst = gap
    if not found:
        return None

    best = min(real, key=lambda c: (c.rank, c.field_id or 0))
    others = [c for c in real if c is not best]
    reason = (
        f"{_describe(best.doc_type)} ranks above "
        f"{', '.join(_describe(c.doc_type) for c in others[:2])} in the source "
        f"hierarchy, so it is suggested. Nothing is selected until a reviewer "
        f"chooses a value and records why."
    )
    return ConflictFound(field_key, label, real, worst, best.field_id, reason)


def _describe(t: DocumentType) -> str:
    return {
        DocumentType.RHP: "the red herring prospectus",
        DocumentType.EXCHANGE: "an exchange filing",
        DocumentType.PRICE_BAND_AD: "the price band advertisement",
        DocumentType.RATING: "the rating rationale",
        DocumentType.ANCHOR: "the anchor intimation",
        DocumentType.POLICY: "the investment policy",
        DocumentType.EXPOSURE: "the exposure summary",
        DocumentType.SNAPSHOT: "a public snapshot",
        DocumentType.PREVIOUS_NOTE: "a previous note",
        DocumentType.TEMPLATE: "a template",
    }.get(t, t.value)


def hierarchy() -> list[tuple[int, str]]:
    """The hierarchy, best first, for display."""
    seen: dict[int, str] = {}
    for doc_type, rank in sorted(SOURCE_RANK.items(), key=lambda kv: kv[1]):
        seen.setdefault(rank, _describe(doc_type))
    return sorted(seen.items())


# --------------------------------------------------------------- scanning

def scan(db, run_id: str, tolerance: Decimal = DEFAULT_TOLERANCE) -> list:
    """Compare every verified reading of each field across documents.

    Conflicts already recorded are left alone, resolved or not. Re-running the
    scan after an extraction pass adds what is new; it never quietly closes
    what a reviewer has not looked at.
    """
    from sqlalchemy import select

    from backend.models.core import Conflict, Document, ExtractedField, VerificationStatus
    from backend.services.audit import record

    rows = db.execute(
        select(ExtractedField, Document)
        .outerjoin(Document, ExtractedField.document_id == Document.id)
        .where(ExtractedField.run_id == run_id,
               ExtractedField.status == VerificationStatus.VERIFIED)
        .order_by(ExtractedField.field_key, ExtractedField.id)
    ).all()

    grouped: dict[str, list[Candidate]] = {}
    labels: dict[str, str] = {}
    for ef, doc in rows:
        if doc is None:
            continue
        labels.setdefault(ef.field_key, ef.label)
        grouped.setdefault(ef.field_key, []).append(Candidate(
            field_id=ef.id, field_key=ef.field_key,
            value=ef.raw_value or "",
            canonical_value=(Decimal(ef.canonical_text)
                             if ef.canonical_text else None),
            unit=ef.canonical_unit or ef.unit, doc_type=doc.doc_type,
            doc_name=doc.file_name, page=ef.page, quote=ef.quote or "",
        ))

    known = {
        c.field_key for c in db.execute(
            select(Conflict).where(Conflict.run_id == run_id)
        ).scalars().all()
    }

    opened = []
    for field_key, candidates in grouped.items():
        if field_key in known:
            continue
        # One reading per document; two passes over the same document are a
        # second-pass agreement check, not a disagreement between sources.
        by_doc: dict[str, Candidate] = {}
        for candidate in candidates:
            by_doc.setdefault(candidate.doc_name, candidate)
        found = detect(field_key, labels[field_key], list(by_doc.values()),
                       tolerance)
        if found is None:
            continue
        row = Conflict(
            run_id=run_id, field_key=field_key, label=found.label,
            candidates=[c.to_dict() for c in found.candidates],
            suggested_field_id=found.suggested_field_id,
            gap_pct=float(found.gap_pct) if found.gap_pct is not None else None,
            resolved=False,
        )
        db.add(row)
        db.flush()
        record(db, run_id, "conflict.raised", subject=field_key,
               reason=found.suggested_reason,
               payload={"candidates": row.candidates,
                        "gap_pct": row.gap_pct}, commit=False)
        opened.append(row)

    db.commit()
    return opened
