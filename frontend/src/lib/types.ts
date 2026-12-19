export interface BBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface DocumentRow {
  id: number;
  doc_id: string;
  file_name: string;
  doc_type: string;
  confidentiality: string;
  checksum_sha256: string;
  page_count: number;
  is_scanned: boolean;
  parse_state: string;
  version_label: string | null;
  effective_date: string | null;
  source_owner: string | null;
  retrieved_at: string | null;
  notes: string | null;
  ingested_at: string;
  rank: number;
  readable: boolean;
}

export type FieldStatus =
  | "pending"
  | "verified"
  | "failed"
  | "missing"
  | "conflicted";

export interface FieldRow {
  id: number;
  field_key: string;
  label: string;
  group: string;
  criticality: "critical" | "non_critical";
  status: FieldStatus;
  raw_value: string | null;
  canonical_value: string | null;
  canonical_unit: string | null;
  unit: string | null;
  period: string | null;
  document_id: number | null;
  document_name: string | null;
  page: number | null;
  quote: string | null;
  bbox: BBox | null;
  model_confidence: number | null;
  missing_reason: string | null;
  gate_report: Record<string, unknown> | null;
  pass_index: number;
  model_name: string | null;
  created_at: string;
}

export interface CatalogueField {
  key: string;
  label: string;
  group: string;
  unit: string | null;
  period: string | null;
  source: string;
  criticality: string;
  second_pass: boolean;
}

export interface ConflictRow {
  id: number;
  field_key: string;
  label: string;
  candidates: Array<{
    field_id: number | null;
    value: string;
    canonical_value: string | null;
    unit: string | null;
    doc_type: string;
    doc_name: string;
    page: number | null;
    quote: string;
    rank: number;
  }>;
  suggested_field_id: number | null;
  suggested_reason: string;
  gap_pct: number | null;
  resolved: boolean;
  decision_id: number | null;
  created_at: string;
}

export interface MetricRow {
  key: string;
  label: string;
  value: string | null;
  display: string;
  unit: string;
  period: string | null;
  formula: string;
  inputs: Array<{
    key: string;
    value: string;
    unit: string;
    source: string;
    page: number | null;
    period: string | null;
  }>;
  status: "computed" | "blocked";
  blocked_reason: string | null;
  note: string;
}

export interface LineageNode {
  key: string;
  value: string;
  unit: string;
  period: string | null;
  origin: string;
  document_id: number | null;
  document: string;
  page: number | null;
  quote: string;
  bbox: BBox | null;
  reviewer: string;
  rationale: string;
}

export interface Lineage {
  key: string;
  label: string;
  value: string | null;
  display: string;
  unit: string;
  formula: string;
  status: string;
  blocked_reason: string | null;
  inputs: LineageNode[];
}

export type CheckStatus =
  | "pass"
  | "fail"
  | "conditional"
  | "manual_review"
  | "blocked";

export interface CheckRow {
  rule_id: string;
  name: string;
  clause: string;
  status: CheckStatus;
  threshold: string | null;
  actual: string | null;
  headroom: string | null;
  reason: string;
  inputs: Array<Record<string, unknown>>;
  policy_version: string;
  policy_hash: string;
  reviewer_note: string | null;
}

export interface ExceptionRow {
  category: string;
  severity: "high" | "medium" | "low";
  subject: string;
  detail: string;
  action: string;
  source: string;
  page: number | null;
  quote: string;
}

export interface OutputRow {
  id: number;
  kind: "working" | "ic_note" | "exceptions" | "audit";
  version: number;
  checksum_sha256: string;
  reconciled: boolean;
  reconcile_report: {
    status: string;
    checked: number;
    matched: number;
    summary: string;
    divergences: Array<Record<string, unknown>>;
  } | null;
  policy_hash: string | null;
  model_name: string | null;
  created_at: string;
}

export interface AuditRow {
  seq: number;
  actor: string;
  actor_kind: "system" | "human";
  action: string;
  subject: string | null;
  source_ref: string | null;
  before_value: string | null;
  after_value: string | null;
  reason: string | null;
  payload: Record<string, unknown> | null;
  at: string;
  prev_hash: string;
  entry_hash: string;
}

export interface Chain {
  intact: boolean;
  length: number;
  broken_at: number | null;
  detail: string;
}

export interface RunRow {
  run_id: string;
  issuer: string;
  stage: string;
  model_name: string | null;
  policy_hash: string | null;
  created_at: string;
  documents: number;
  verified_fields: number;
  open_conflicts: number;
  audit_events: number;
}

export interface RunSummary {
  run: RunRow;
  issuer: string;
  policy_version: string;
  policy_hash: string;
  model_name: string;
  facts: number;
  withheld: Record<string, string>;
  metrics_computed: number;
  metrics_blocked: number;
  checks: Partial<Record<CheckStatus, number>>;
  exceptions: Record<string, number>;
  blocking_exceptions: number;
  chain: Chain;
}

export interface Health {
  status: string;
  policy: { version: string; hash: string; rules: number };
  catalogue: {
    version: string;
    digest: string;
    fields: number;
    critical: number;
  };
  model: { name: string; configured: boolean; note: string };
  database: string;
  bundled_sources: boolean;
}

export interface ReleaseResult {
  ok: boolean;
  files: Record<string, string>;
  versions: Record<string, number>;
  reconcile: {
    status: string;
    checked: number;
    matched: number;
    summary: string;
  } | null;
  audit_chain: Record<string, unknown> | null;
  blocking_exceptions: number;
}

export interface Measure {
  key: string;
  title: string;
  /** Percent as a fixed string, or null when the system cannot answer. */
  value: string | null;
  numerator: number;
  denominator: number;
  method: string;
  basis: string;
  target: string | null;
  caveats: string[];
  detail: Record<string, unknown>;
  measured: boolean;
  meets_target: boolean | null;
}

export interface ScorecardBody {
  run_id: string;
  gold_digest: string;
  policy_hash: string;
  model_name: string;
  measures: Measure[];
  measured: number;
  total: number;
  meeting_target: number;
}

export type GoldOutcome =
  | "agree"
  | "disagree"
  | "missed"
  | "invented"
  | "absent_both"
  | "unannotated";

export interface GoldRow {
  key: string;
  outcome: GoldOutcome;
  expected: string | null;
  found: string | null;
  detail: string;
  annotator: string;
  document: string;
  page: number | null;
  quote: string;
  note: string;
  absent: boolean;
}

export interface GoldSetBody {
  run_id: string;
  gold_digest: string;
  version: string;
  annotated_on: string;
  fields_compared: number;
  fields_judged: number;
  agree: number;
  disagree: number;
  missed: number;
  invented: number;
  absent_in_both: number;
  unannotated: number;
  accuracy_pct: string | null;
  rows: GoldRow[];
}
