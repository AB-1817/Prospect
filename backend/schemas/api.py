"""Response shapes.

Written out rather than serialised straight from the ORM, because what the
screens are allowed to see is a decision, not an accident of which columns a
table happens to have. The verification status, the page and the quote travel
with every value; a client that wanted to show a number without its source
would have to work at it.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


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


class ExceptionOut(BaseModel):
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

class RunCreate(BaseModel):
    issuer: str = Field(min_length=1, max_length=256)
    run_id: str | None = Field(default=None, max_length=64)


class DecisionIn(BaseModel):
    """A reviewer choosing, or correcting. One of the two, never neither."""

    chosen_field_id: int | None = None
    override_value: str | None = None
    override_unit: str | None = None
    rationale: str = Field(min_length=3, max_length=2000)
    reviewer: str | None = Field(default=None, max_length=128)


class CheckNoteIn(BaseModel):
    reviewer_note: str = Field(min_length=3, max_length=2000)
    reviewer: str | None = Field(default=None, max_length=128)


class ExtractionIn(BaseModel):
    document_id: int | None = None
    only: list[str] | None = None
    limit: int | None = Field(default=None, ge=1, le=200)


class ReleaseIn(BaseModel):
    reviewer: str | None = Field(default=None, max_length=128)
    narrative: dict[str, str] | None = None
