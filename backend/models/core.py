"""Domain model.

Two rules shape these tables:

1. What the system read and what a person decided are separate rows.
   An extraction is never edited; a correction is a new FieldDecision.
2. Nothing is deleted. Regeneration writes a new version.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base


def utcnow() -> datetime:
    """Naive UTC.

    The audit chain hashes the timestamp, so the value read back must be
    byte-for-byte the value written. A timezone-aware datetime does not
    survive the round trip through every backend we support, and a hash that
    depends on the driver is no hash at all.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Confidentiality(str, enum.Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class DocumentType(str, enum.Enum):
    RHP = "rhp"
    ANCHOR = "anchor"
    EXCHANGE = "exchange"
    POLICY = "policy"
    SNAPSHOT = "snapshot"
    EXPOSURE = "exposure"
    RATING = "rating"
    RESULTS = "results"          # financial results filed after listing
    PRICE_BAND_AD = "price_band_ad"
    TEMPLATE = "template"
    PREVIOUS_NOTE = "previous_note"


#: Source hierarchy from the problem statement. Lower rank wins.
SOURCE_RANK: dict[DocumentType, int] = {
    DocumentType.RHP: 1,
    DocumentType.EXCHANGE: 2,
    DocumentType.PRICE_BAND_AD: 2,
    DocumentType.RATING: 2,
    DocumentType.RESULTS: 2,
    DocumentType.ANCHOR: 3,
    DocumentType.POLICY: 4,
    DocumentType.EXPOSURE: 4,
    DocumentType.SNAPSHOT: 5,
    DocumentType.PREVIOUS_NOTE: 6,
    DocumentType.TEMPLATE: 6,
}


class VerificationStatus(str, enum.Enum):
    PENDING = "pending"          # extracted, gate not yet run
    VERIFIED = "verified"        # quote found on page, number inside quote
    FAILED = "failed"            # gate rejected it -> exception report
    MISSING = "missing"          # model found nothing; no value invented
    CONFLICTED = "conflicted"    # another source disagrees; awaiting a human


class Criticality(str, enum.Enum):
    CRITICAL = "critical"
    NON_CRITICAL = "non_critical"


class MetricStatus(str, enum.Enum):
    COMPUTED = "computed"
    BLOCKED = "blocked"          # a guard refused to compute


class CheckStatus(str, enum.Enum):
    PASS = "pass"
    FAIL = "fail"
    CONDITIONAL = "conditional"
    MANUAL_REVIEW = "manual_review"
    BLOCKED = "blocked"          # inputs or policy version uncertain


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    file_name: Mapped[str] = mapped_column(String(512))
    stored_path: Mapped[str] = mapped_column(String(1024))
    doc_type: Mapped[DocumentType] = mapped_column(Enum(DocumentType))
    version_label: Mapped[str | None] = mapped_column(String(128))
    effective_date: Mapped[str | None] = mapped_column(String(64))
    source_owner: Mapped[str | None] = mapped_column(String(256))
    confidentiality: Mapped[Confidentiality] = mapped_column(
        Enum(Confidentiality), default=Confidentiality.PUBLIC
    )
    checksum_sha256: Mapped[str] = mapped_column(String(64), index=True)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    is_scanned: Mapped[bool] = mapped_column(Boolean, default=False)
    retrieved_at: Mapped[str | None] = mapped_column(String(64))  # snapshot timestamp
    ingested_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    parse_state: Mapped[str] = mapped_column(String(32), default="pending")
    #: ISO dates. `published_on` is when the public could first read the
    #: document; it decides what a point-in-time appraisal may use.
    published_on: Mapped[str | None] = mapped_column(String(10))
    published_basis: Mapped[str | None] = mapped_column(String(256))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str | None] = mapped_column(Text)

    fields: Mapped[list[ExtractedField]] = relationship(back_populates="document")

    @property
    def rank(self) -> int:
        return SOURCE_RANK.get(self.doc_type, 9)


class ExtractedField(Base):
    """One value the system read out of one document. Never edited."""

    __tablename__ = "extracted_fields"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    field_key: Mapped[str] = mapped_column(String(128), index=True)
    label: Mapped[str] = mapped_column(String(256))
    group: Mapped[str] = mapped_column(String(64), default="other")
    criticality: Mapped[Criticality] = mapped_column(
        Enum(Criticality), default=Criticality.NON_CRITICAL
    )

    raw_value: Mapped[str | None] = mapped_column(Text)
    value_num: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(32))
    period: Mapped[str | None] = mapped_column(String(32))

    # Canonical form the engines consume.
    #
    # The value is kept twice. canonical_text is the authority: it is the
    # Decimal written out in full, and it is what the engines read back.
    # canonical_value is a float kept only so the database can sort, filter
    # and aggregate. Nothing is ever computed from the float, because a
    # binary float cannot hold 852.18322 and a system that promises exact
    # arithmetic must not store its numbers in something that rounds them.
    canonical_text: Mapped[str | None] = mapped_column(String(64))
    canonical_value: Mapped[float | None] = mapped_column(Float)
    canonical_unit: Mapped[str | None] = mapped_column(String(32))

    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))
    page: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str | None] = mapped_column(Text)
    bbox: Mapped[dict | None] = mapped_column(JSON)
    model_confidence: Mapped[float | None] = mapped_column(Float)

    status: Mapped[VerificationStatus] = mapped_column(
        Enum(VerificationStatus), default=VerificationStatus.PENDING, index=True
    )
    gate_report: Mapped[dict | None] = mapped_column(JSON)
    missing_reason: Mapped[str | None] = mapped_column(Text)
    pass_index: Mapped[int] = mapped_column(Integer, default=1)  # 1 or 2 (second pass)

    model_name: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    document: Mapped[Document | None] = relationship(back_populates="fields")

    __table_args__ = (
        UniqueConstraint("run_id", "field_key", "document_id", "pass_index",
                         name="uq_field_per_doc_pass"),
    )

    @property
    def is_usable(self) -> bool:
        """Only a verified value may reach an output."""
        return self.status == VerificationStatus.VERIFIED


class FieldDecision(Base):
    """What a person decided. Kept apart from what the system read."""

    __tablename__ = "field_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    field_key: Mapped[str] = mapped_column(String(128), index=True)
    chosen_field_id: Mapped[int | None] = mapped_column(ForeignKey("extracted_fields.id"))
    override_value: Mapped[str | None] = mapped_column(Text)
    override_value_num: Mapped[float | None] = mapped_column(Float)
    override_unit: Mapped[str | None] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text)
    reviewer: Mapped[str] = mapped_column(String(128))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # The evidence a correction rests on, verified by the same gate.
    canonical_text: Mapped[str | None] = mapped_column(String(64))
    evidence_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"))
    evidence_page: Mapped[int | None] = mapped_column(Integer)
    evidence_quote: Mapped[str | None] = mapped_column(Text)
    evidence_bbox: Mapped[dict | None] = mapped_column(JSON)
    evidence_report: Mapped[dict | None] = mapped_column(JSON)
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)


class Conflict(Base):
    """Two sources disagree. The system records it and selects nothing."""

    __tablename__ = "conflicts"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    field_key: Mapped[str] = mapped_column(String(128), index=True)
    label: Mapped[str] = mapped_column(String(256))
    candidates: Mapped[list] = mapped_column(JSON)   # [{field_id, value, unit, doc, page, rank}]
    suggested_field_id: Mapped[int | None] = mapped_column(Integer)  # highest-ranked source
    gap_pct: Mapped[float | None] = mapped_column(Float)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    decision_id: Mapped[int | None] = mapped_column(ForeignKey("field_decisions.id"))
    reopened: Mapped[int | None] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Metric(Base):
    """A computed number with its formula and the fields it came from."""

    __tablename__ = "metrics"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    key: Mapped[str] = mapped_column(String(128), index=True)
    label: Mapped[str] = mapped_column(String(256))
    result: Mapped[str | None] = mapped_column(String(64))      # Decimal as text, unrounded
    display: Mapped[str | None] = mapped_column(String(128))
    unit: Mapped[str | None] = mapped_column(String(32))
    period: Mapped[str | None] = mapped_column(String(32))
    formula: Mapped[str] = mapped_column(Text)
    inputs: Mapped[list] = mapped_column(JSON)   # [{key, value, unit, source, page}]
    status: Mapped[MetricStatus] = mapped_column(Enum(MetricStatus), default=MetricStatus.COMPUTED)
    exception_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ComplianceCheck(Base):
    __tablename__ = "compliance_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    rule_id: Mapped[str] = mapped_column(String(64), index=True)
    rule_name: Mapped[str] = mapped_column(String(256))
    clause_ref: Mapped[str] = mapped_column(String(128))
    threshold: Mapped[str | None] = mapped_column(String(128))
    actual: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[CheckStatus] = mapped_column(Enum(CheckStatus))
    headroom: Mapped[str | None] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(Text)
    inputs: Mapped[list] = mapped_column(JSON)
    policy_version: Mapped[str] = mapped_column(String(64))
    policy_hash: Mapped[str] = mapped_column(String(64))
    reviewer_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Exception_(Base):
    __tablename__ = "exceptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    category: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(32), default="medium")
    subject: Mapped[str] = mapped_column(String(256))
    detail: Mapped[str] = mapped_column(Text)
    ref: Mapped[dict | None] = mapped_column(JSON)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class OutputVersion(Base):
    __tablename__ = "output_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32))     # working | ic_note | exceptions | audit
    version: Mapped[int] = mapped_column(Integer, default=1)
    path: Mapped[str] = mapped_column(String(1024))
    checksum_sha256: Mapped[str] = mapped_column(String(64))
    policy_hash: Mapped[str | None] = mapped_column(String(64))
    model_name: Mapped[str | None] = mapped_column(String(128))
    reconciled: Mapped[bool] = mapped_column(Boolean, default=False)
    reconcile_report: Mapped[dict | None] = mapped_column(JSON)
    release_id: Mapped[int | None] = mapped_column(ForeignKey("releases.id"))
    status: Mapped[str | None] = mapped_column(String(16), default="draft")  # draft | approved
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditEvent(Base):
    """Append-only, hash-chained. Each row seals the one before it."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    seq: Mapped[int] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(128))
    actor_kind: Mapped[str] = mapped_column(String(16), default="system")  # system | human
    action: Mapped[str] = mapped_column(String(128), index=True)
    subject: Mapped[str | None] = mapped_column(String(256))
    source_ref: Mapped[str | None] = mapped_column(String(256))
    before_value: Mapped[str | None] = mapped_column(Text)
    after_value: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSON)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), index=True)


class Run(Base):
    """One appraisal of one issuer."""

    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    issuer: Mapped[str] = mapped_column(String(256))
    stage: Mapped[str] = mapped_column(String(32), default="documents")
    model_name: Mapped[str | None] = mapped_column(String(128))
    policy_hash: Mapped[str | None] = mapped_column(String(64))
    #: The appraisal may use nothing published after this date.
    decision_date: Mapped[str | None] = mapped_column(String(10))
    milestones: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RunDocument(Base):
    """Which documents belong to which review case.

    The bytes of a document are stored once. Membership is per case, so one
    issuer's papers are never visible or usable in another's appraisal.
    """

    __tablename__ = "run_documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    added_by: Mapped[str | None] = mapped_column(String(128))
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    __table_args__ = (UniqueConstraint("run_id", "document_id",
                                       name="uq_run_document"),)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16))
    password_hash: Mapped[str] = mapped_column(String(256))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuthSession(Base):
    """A signed-in session. Only the hash of its token is stored."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Signoff(Base):
    """A reviewer's acceptance of one open item, tied to what they saw.

    It names the evidence and policy versions it was given against. If either
    moves, the sign-off no longer counts.
    """

    __tablename__ = "signoffs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(16))          # check | exception
    item_key: Mapped[str] = mapped_column(String(320), index=True)
    status_seen: Mapped[str] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text)
    evidence_hash: Mapped[str] = mapped_column(String(64))
    policy_hash: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reviewer: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Release(Base):
    """One set of outputs, bound to the evidence and policy behind it."""

    __tablename__ = "releases"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | approved
    evidence_hash: Mapped[str] = mapped_column(String(64))
    evidence: Mapped[dict] = mapped_column(JSON)
    policy_version: Mapped[str] = mapped_column(String(64))
    policy_hash: Mapped[str] = mapped_column(String(64))
    decision_date: Mapped[str | None] = mapped_column(String(10))
    draft_id: Mapped[int | None] = mapped_column(ForeignKey("releases.id"))
    created_by: Mapped[str] = mapped_column(String(128))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    approved_by: Mapped[str | None] = mapped_column(String(128))
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval_note: Mapped[str | None] = mapped_column(Text)
