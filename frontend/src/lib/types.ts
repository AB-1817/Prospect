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
  published_on: string | null;
  published_basis: string | null;
  admissible: boolean;
  excluded_because: string;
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

export interface Routing {
  field_key: string;
  label: string;
  period: string | null;
  document: string;
  sections: string[];
  keywords: string[];
  why: string;
  pages: Array<{
    rank: number;
    printed_page: number;
    shown_to_the_model: boolean;
    characters: number;
    columns: Array<{ period: string; heading: string }>;
  }>;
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
  reopened: number;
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
  checksum: string;
  published_on: string | null;
  cell: CellProof | null;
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
  note: string;
  evidence_hash: string;
  decision_date: string | null;
  policy: {
    version: string;
    hash: string;
    checks: Array<{ rule_id: string; name: string; status: CheckStatus; clause: string }>;
  };
  releases: ReleaseRow[];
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
  signed_off_by: string | null;
}

export interface ExceptionRow {
  key: string;
  signed_off_by: string | null;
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
  release_id: number | null;
  status: "draft" | "approved";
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
  decision_date: string | null;
  data_origin: "model" | "seeded" | "mixed" | "none";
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

/** Which row, column and period the page itself gives a figure. */
export interface CellProof {
  status: string;
  reason: string;
  period: string | null;
  basis: string | null;
  row_label: string;
  column_label: string;
  unit: string | null;
}

export interface ReleaseRow {
  id: number;
  version: number;
  status: "draft" | "approved" | "superseded";
  evidence_hash: string;
  policy_hash: string;
  policy_version: string;
  decision_date: string | null;
  created_by: string;
  created_at: string;
  approved_by: string | null;
  approved_at: string | null;
  approval_note: string | null;
}

export interface Readiness {
  ready: boolean;
  blockers: Array<{
    kind: string;
    key: string;
    title: string;
    detail: string;
    can_sign_off: boolean;
  }>;
  evidence_hash: string;
  policy_hash: string;
  policy_version: string;
  decision_date: string | null;
  draft: ReleaseRow | null;
  you_may_approve: boolean;
  why_not: string | null;
}

export interface PointInTime {
  decision_date: string | null;
  views: Array<{
    as_of: string;
    facts: number;
    metrics_computed: number;
    documents: Array<{
      file_name: string;
      published_on: string | null;
      used: boolean;
      why_not: string;
    }>;
  }>;
  changes: Array<{
    from: string;
    to: string;
    added: Record<string, string>;
    changed: Record<string, [string, string]>;
  }>;
}

export interface Capacity {
  bid_cr: string;
  within_every_limit: boolean;
  breaches: string[];
  untested: string[];
  binding: string | null;
  maximum_bid: { lots: string; shares: string; value_cr: string } | null;
  limits: Array<{
    id: string;
    kind: string;
    name: string;
    formula: string;
    ceiling: string | null;
    used: string | null;
    after: string | null;
    headroom: string | null;
    status: "within" | "breach" | "not tested";
    simulated: boolean;
    clause: string;
    covers: string;
    /** published, lower_bound_from_published, simulated, not_published … */
    bases: string[];
    why_not_tested: string;
  }>;
  simulated: boolean;
  position_label: string;
  position_as_of: string | null;
  position_provenance: Record<string, { basis: string; source: string; working: string }>;
  regulation_confirmed: boolean;
  confirmed_on: string | null;
  base_rule: string;
  citation: {
    title?: string;
    reference?: string;
    dated?: string;
    paragraphs?: string;
    url?: string;
  };
}

export interface GroupNote {
  entities: Array<{
    name: string;
    role: string;
    page: number | null;
    document: string;
    normalised: string;
  }>;
  named: number;
  group_companies: { text: string | null; page: number | null; note: string };
  what_is_missing: string;
  so_the_check: string;
}

export interface RiskFlag {
  key: string;
  title: string;
  status: "raised" | "clear" | "not_assessed";
  threshold: string;
  attention: string;
  finding: string;
  formula: string;
  inputs: Array<{ label: string; value: string; page: number | null }>;
  questions: string[];
  caveat: string;
}

export interface Explained {
  kind: string;
  detail: string;
  definitions: Array<{ key: string; label: string; value: string; formula: string }>;
}

export interface Timeline {
  milestones: Record<string, string>;
  events: Array<{ label: string; date: string | null; source: string }>;
  tranches: Array<{
    share_pct: string;
    free_on: string;
    locked: boolean;
    days_left: number;
    shares: string | null;
  }>;
  price_is_assumed: boolean;
  stop_loss_price: string | null;
  alert: { price: string; triggered: boolean; message?: string } | null;
  note: string;
}

export interface Evaluation {
  measured: boolean;
  routing?: {
    overall: {
      fields: number;
      "hit@1": number;
      "hit@6": number;
      mrr: number;
      never_routed: string[];
    };
  };
  note?: string;
  measured_at?: string;
  issuers?: number;
  gate?: {
    annotations_passed: number;
    wrong_figures_offered: number;
    wrong_figures_accepted: number;
  };
  live?: {
    model: string;
    second_model: string | null;
    /** How many fields each model actually answered. */
    answered_by: Record<string, number>;
    /** Said once per run when a provider's allowance ran out. */
    fell_back: string[];
    /** Which stage lost each reading that did not make it. */
    where_it_was_lost: {
      counts: Record<string, number>;
      advice: Record<string, string>;
    };
    fields: number;
    not_run: number;
    correct: number;
    wrong_accepted: number;
    wrong_refused: number;
    right_refused: number;
    not_found: number;
    coverage_pct: string | null;
    accepted_that_are_right_pct: string | null;
    seconds: number;
    rows: Array<{
      key: string;
      outcome: string;
      read: string | null;
      expected: string;
      reason: string;
      model: string | null;
      stage: string;
      routed_to_the_answer: boolean | null;
    }>;
  };
}

/* --------------------------------------------------- IPO Research (optional)
 *
 * The research subsystem is a separate, optional feature behind the
 * RAG_ENABLED flag. Its types live here rather than beside it so the screen
 * imports from one place like every other screen, but nothing above depends
 * on anything below: with the flag off, `ResearchStatus.enabled` is false and
 * the screen says so.
 */

export interface ResearchCitation {
  chunk_id: string;
  document_id: number;
  doc_id: string;
  file_name: string;
  doc_type: string;
  version_label: string | null;
  page: number;
  pdf_page: number;
  section: string;
  table_id: string | null;
  row_label: string;
  confidentiality: string;
  is_scanned: boolean;
  ocr_confidence: number | null;
}

export interface ResearchEvidence {
  chunk_id: string;
  text: string;
  score: number;
  ranks: Record<string, number>;
  retriever_scores: Record<string, number>;
  citation: ResearchCitation;
}

export interface ResearchAnswer {
  question: string;
  /** evidence | synthesis | abstained */
  mode: string;
  state: string;
  answer: string;
  citations: ResearchCitation[];
  evidence: ResearchEvidence[];
  grounding: {
    claims: Array<{
      sentence: string;
      supported: boolean;
      reason: string;
      unsupported_figures: string[];
    }>;
    supported: number;
    unsupported: number;
    faithfulness: number | null;
  } | null;
  removed_sentences: string[];
  conflicts: Array<{ documents: string[]; note: string }>;
  retrieval: {
    plan: {
      original: string;
      intent: string;
      route: string;
      periods: string[];
      expansions: string[];
      prefer_doc_types: string[];
      notes: string[];
    };
    selected: ResearchEvidence[];
    considered: number;
    stages: Record<string, number | string>;
    timings_ms: Record<string, number>;
    withheld: Record<string, number>;
    dense: string;
    context_words: number;
  } | null;
  model: string | null;
  timings_ms: Record<string, number>;
  warnings: string[];
  /** Present when the question belongs to the verified store or the engine. */
  deferred_to?: {
    route: string;
    where: string;
    why: string;
    screens: string[];
  };
}

export type ResearchStatus =
  | { enabled: false; reason: string }
  | {
      enabled: true;
      index: {
        case_id: string;
        index_version: string;
        corpus_fingerprint: string;
        chunks: number;
        documents: Array<{
          document_id: number;
          file_name: string;
          doc_type: string;
          confidentiality: string;
          pages: number;
          chunks: number;
        }>;
        documents_skipped: Array<{ file_name: string; reason: string }>;
        dense: string;
        dense_vectors: number;
        built_at: number;
        build_seconds: number;
      };
      visible_to_you: number;
      withheld_from_you: Record<string, number>;
      config: {
        index_version: string;
        dense_enabled: boolean;
        final_k: number;
        context_word_budget: number;
      };
    };
