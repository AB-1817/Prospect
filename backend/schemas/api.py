"""Response shapes.

Written out rather than serialised straight from the ORM, because what the
screens are allowed to see is a decision, not an accident of which columns a
table happens to have. The verification status, the page and the quote travel
with every value; a client that wanted to show a number without its source
would have to work at it.
"""

from __future__ import annotations

from datetime import datetime

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.models.core import Confidentiality, DocumentType


class DocumentOut(BaseModel):
    id: int
    doc_id: str
    file_name: str
    doc_type: str
    confidentiality: str
    checksum_sha256: str
    page_count: int
    is_scanned: bool
    parse_state: str
    version_label: str | None = None
    effective_date: str | None = None
    source_owner: str | None = None
    retrieved_at: str | None = None
    notes: str | None = None
    ingested_at: datetime
    published_on: str | None = None
    published_basis: str | None = None
    #: False when the decision date keeps this document out of the appraisal.
    admissible: bool = True
    excluded_because: str = ""
    rank: int
    readable: bool = True


class BBox(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float


class FieldOut(BaseModel):
    id: int
    field_key: str
    label: str
    group: str
    criticality: str
    status: str
    raw_value: str | None = None
    canonical_value: str | None = None
    canonical_unit: str | None = None
    unit: str | None = None
    period: str | None = None
    document_id: int | None = None
    document_name: str | None = None
    page: int | None = None
    quote: str | None = None
    bbox: BBox | None = None
    model_confidence: float | None = None
    missing_reason: str | None = None
    gate_report: dict | None = None
    pass_index: int = 1
    model_name: str | None = None
    created_at: datetime


class DecisionOut(BaseModel):
    id: int
    field_key: str
    chosen_field_id: int | None = None
    override_value: str | None = None
    override_unit: str | None = None
    canonical_value: str | None = None
    superseded: bool = False
    evidence_document: str | None = None
    evidence_document_id: int | None = None
    evidence_page: int | None = None
    evidence_quote: str | None = None
    rationale: str
    reviewer: str
    decided_at: datetime


class ConflictOut(BaseModel):
    id: int
    field_key: str
    label: str
    candidates: list[dict]
    suggested_field_id: int | None = None
    suggested_reason: str = ""
    gap_pct: float | None = None
    resolved: bool
    reopened: int = 0
    decision_id: int | None = None
    created_at: datetime


class MetricOut(BaseModel):
    key: str
    label: str
    value: str | None = None
    display: str
    unit: str
    period: str | None = None
    formula: str
    inputs: list[dict]
    status: str
    blocked_reason: str | None = None
    note: str = ""


class CheckOut(BaseModel):
    rule_id: str
    name: str
    clause: str
    status: str
    threshold: str | None = None
    actual: str | None = None
    headroom: str | None = None
    reason: str
    inputs: list[dict]
    policy_version: str
    policy_hash: str
    reviewer_note: str | None = None
    signed_off_by: str | None = None


class ExceptionOut(BaseModel):
    key: str = ""
    signed_off_by: str | None = None
    category: str
    severity: str
    subject: str
    detail: str
    action: str
    source: str = ""
    page: int | None = None
    quote: str = ""


class OutputOut(BaseModel):
    id: int
    kind: str
    version: int
    checksum_sha256: str
    reconciled: bool
    reconcile_report: dict | None = None
    policy_hash: str | None = None
    model_name: str | None = None
    created_at: datetime
    release_id: int | None = None
    status: str = "draft"


class AuditOut(BaseModel):
    seq: int
    actor: str
    actor_kind: str
    action: str
    subject: str | None = None
    source_ref: str | None = None
    before_value: str | None = None
    after_value: str | None = None
    reason: str | None = None
    payload: dict | None = None
    at: datetime
    prev_hash: str
    entry_hash: str


class ChainOut(BaseModel):
    intact: bool
    length: int
    broken_at: int | None = None
    detail: str


class RunOut(BaseModel):
    run_id: str
    issuer: str
    stage: str
    model_name: str | None = None
    policy_hash: str | None = None
    decision_date: str | None = None
    #: "model" or "seeded": where this case's readings came from.
    data_origin: str = "none"
    created_at: datetime
    documents: int = 0
    verified_fields: int = 0
    open_conflicts: int = 0
    audit_events: int = 0


class RunSummary(BaseModel):
    """What the whole workspace shows at a glance."""

    run: RunOut
    issuer: str
    policy_version: str
    policy_hash: str
    model_name: str
    facts: int
    withheld: dict[str, str]
    metrics_computed: int
    metrics_blocked: int
    checks: dict[str, int]
    exceptions: dict[str, int]
    blocking_exceptions: int
    chain: ChainOut


# ------------------------------------------------------------- requests

class Request(BaseModel):
    """Unknown fields are an error, so a body that tries to name a reviewer
    or a role is refused rather than quietly ignored."""

    model_config = ConfigDict(extra="forbid")


ISO_DATE = r"^\d{4}-\d{2}-\d{2}$"


class LoginIn(Request):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class RoleIn(Request):
    """Entering as a role, with no password, where that is allowed."""

    role: str = Field(min_length=1, max_length=32)


class RunCreate(Request):
    issuer: str = Field(min_length=1, max_length=256, pattern=r"\S")
    run_id: str | None = Field(default=None, max_length=64,
                               pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    decision_date: str | None = Field(default=None, pattern=ISO_DATE)


class DecisionDateIn(Request):
    decision_date: str | None = Field(default=None, pattern=ISO_DATE)
    rationale: str = Field(max_length=2000)


class PublicationDateIn(Request):
    published_on: str = Field(pattern=ISO_DATE)
    rationale: str = Field(max_length=2000)


class DocumentClassificationIn(Request):
    doc_type: DocumentType
    confidentiality: Confidentiality
    rationale: str = Field(max_length=2000)


class EvidenceIn(Request):
    document_id: int
    page: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=4000)


class DecisionIn(Request):
    """A reviewer choosing, or correcting. One of the two, never neither."""

    chosen_field_id: int | None = None
    override_value: str | None = Field(default=None, max_length=1000)
    override_unit: str | None = None
    evidence: EvidenceIn | None = None
    rationale: str = Field(max_length=2000)


class MilestonesIn(Request):
    milestones: dict[str, str | None]
    rationale: str = Field(max_length=2000)


class SignoffIn(Request):
    kind: Literal["check", "exception"]
    item_key: str = Field(min_length=1, max_length=320)
    rationale: str = Field(max_length=2000)


class ExtractionIn(Request):
    document_id: int | None = None
    only: list[str] | None = None


class ReleaseIn(Request):
    narrative: dict[str, str] | None = None


class ApprovalIn(Request):
    note: str = Field(max_length=2000)
