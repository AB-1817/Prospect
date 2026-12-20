import type { ReactNode } from "react";
import type { CheckStatus, FieldStatus } from "../lib/types";

/* ── Icons ── */

const PATHS: Record<string, string> = {
  arrow: "M4 12h15m-6-6 6 6-6 6",
  diagonal: "M6 18 18 6M8 6h10v10",
  down: "m6 9 6 6 6-6",
  play: "m8 5 11 7-11 7Z",
  menu: "M4 7h16M4 12h16M4 17h16",
  close: "m6 6 12 12M18 6 6 18",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  file: "M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6",
  check: "m5 12 4 4L19 6",
  search: "M16 16l4 4M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0Z",
  stack: "m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5",
  route: "M4 5h5a3 3 0 0 1 3 3v8a3 3 0 0 0 3 3h5m-4-4 4 4-4 4m-4-12h8m-4-4 4 4-4 4",
  compare: "M4 7h16m-4-4 4 4-4 4M20 17H4m4-4-4 4 4 4",
  calc: "M5 3h14v18H5zM8 7h8M8 11h2m4 0h2m-8 4h2m4 0h2m-8 3h2m4 0h2",
  shield: "m12 3 8 3v6c0 4-4 7-8 9-4-2-8-5-8-9V6l8-3Zm-4 9 3 3 5-6",
  person: "M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2",
  history: "M3 12a9 9 0 1 1 2 6m-2-6V6m0 6h6m3-5v5l3 2",
  alert: "M12 8v5m0 3h.01M12 3l10 18H2L12 3Z",
  table: "M3 4h18v16H3zM3 9h18m-18 5h18M10 9v11m5-11v11",
  target: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Zm-4 0a5 5 0 1 1-10 0 5 5 0 0 1 10 0Z",
  moon: "M20.9 13.4A9 9 0 0 1 10.6 3.1 9 9 0 1 0 20.9 13.4Z",
  sun: "M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19m0-14-1.5 1.5m-11 11L5 19",
  help: "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20Zm-1-7h2v2h-2v-2Zm2-1.6V14h-2v-1.5a1 1 0 0 1 1-1 2 2 0 1 0-2-2h-2a4 4 0 1 1 5 3.9Z",
  upload: "M12 15V3m0 0L8 7m4-4 4 4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2",
  bolt: "m13 2-2 8h6l-5 12 2-8H8l5-12Z",
};

export type IconName = keyof typeof PATHS;

export function Icon({ name, className = "size-5" }: { name: string; className?: string }) {
  return (
    <svg aria-hidden="true" className={`shrink-0 ${className}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d={PATHS[name] ?? PATHS.check} />
    </svg>
  );
}

/* ── Brand mark ── */

export function ProspectMark({ className = "size-9" }: { className?: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 40 40" className={className} fill="none">
      <rect width="40" height="40" rx="20" fill="currentColor" />
      <path d="M12 28V12h8.8a5 5 0 0 1 0 10H16" stroke="var(--color-canvas)" strokeWidth="2" strokeLinecap="round" />
      <path d="m19 27 4 4 7-8" stroke="var(--color-orbit)" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/* ── Card ── */

export function Card({
  title,
  subtitle,
  right,
  children,
  className = "",
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  right?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card animate-fade-in ${className}`}>
      {(title || right) && (
        <header className="flex items-start justify-between gap-4 border-b border-ink-10 px-4 py-3">
          <div>
            {title && <h2 className="text-sm font-semibold text-ink">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-xs text-granite">{subtitle}</p>}
          </div>
          {right}
        </header>
      )}
      {children}
    </section>
  );
}

/* ── Status chips ── */

const FIELD_STATUS: Record<FieldStatus, { label: string; className: string; title: string }> = {
  verified: {
    label: "verified",
    className: "bg-calculated-10 text-calculated ring-calculated-25",
    title: "The quoted sentence was found on the cited page and the number is inside it.",
  },
  failed: {
    label: "rejected",
    className: "bg-refused-10 text-refused ring-refused-25",
    title: "The gate could not confirm this reading, so it reaches no output.",
  },
  missing: {
    label: "not found",
    className: "bg-ink-5 text-granite ring-ink-10",
    title: "No value was found on the pages read. Nothing was invented.",
  },
  conflicted: {
    label: "conflicted",
    className: "bg-assumed-10 text-assumed ring-assumed-25",
    title: "Sources disagree. The field is withheld until a person chooses.",
  },
  pending: {
    label: "pending",
    className: "bg-ink-5 text-granite ring-ink-10",
    title: "Extracted, but the gate has not run yet.",
  },
};

export function StatusChip({ status }: { status: FieldStatus }) {
  const spec = FIELD_STATUS[status] ?? FIELD_STATUS.pending;
  return (
    <span title={spec.title} className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ring-inset ${spec.className}`}>
      {spec.label}
    </span>
  );
}

/* ── Check badge ── */

const CHECK_STATUS: Record<CheckStatus, { label: string; className: string }> = {
  pass: { label: "PASS", className: "bg-calculated-10 text-calculated ring-calculated-25" },
  fail: { label: "FAIL", className: "bg-refused-10 text-refused ring-refused-25" },
  conditional: { label: "CONDITIONAL", className: "bg-assumed-10 text-assumed ring-assumed-25" },
  manual_review: { label: "MANUAL REVIEW", className: "bg-ink-5 text-granite ring-ink-10" },
  blocked: { label: "BLOCKED", className: "bg-refused-10 text-refused ring-refused-25" },
};

export function CheckBadge({ status }: { status: CheckStatus }) {
  const spec = CHECK_STATUS[status] ?? CHECK_STATUS.manual_review;
  return (
    <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold tracking-wide ring-1 ring-inset ${spec.className}`}>
      {spec.label}
    </span>
  );
}

/* ── Provenance ── */

export type Provenance = "extracted" | "calculated" | "assumed" | "draft";

const PROVENANCE: Record<Provenance, { label: string; className: string; title: string }> = {
  extracted: {
    label: "EXTRACTED FACT",
    className: "text-extracted",
    title: "Read from a named document on a named page, and confirmed against that page before it was allowed in.",
  },
  calculated: {
    label: "SYSTEM CALCULATION",
    className: "text-calculated",
    title: "Computed in exact decimal arithmetic from verified facts. No model was involved.",
  },
  assumed: {
    label: "ASSUMPTION",
    className: "text-assumed",
    title: "Entered by a reviewer. Not extracted and not verified.",
  },
  draft: {
    label: "AI DRAFT",
    className: "text-assumed",
    title: "Written by a language model. Prose only, and it needs review.",
  },
};

export function ProvenanceLabel({ kind }: { kind: Provenance }) {
  const spec = PROVENANCE[kind];
  return (
    <span title={spec.title} className={`text-[10px] font-semibold tracking-wider ${spec.className}`}>
      {spec.label}
    </span>
  );
}

/* ── Button ── */

export function Button({
  children,
  onClick,
  variant = "default",
  disabled,
  title,
  type = "button",
}: {
  children: ReactNode;
  onClick?: () => void;
  variant?: "default" | "primary" | "quiet";
  disabled?: boolean;
  title?: string;
  type?: "button" | "submit";
}) {
  const base = "inline-flex items-center justify-center gap-2 rounded-control px-4 py-2 text-xs font-semibold tracking-tight transition-all active:scale-[.98] disabled:cursor-not-allowed";
  const styles = {
    primary: "border-[1.5px] border-ink bg-ink text-canvas hover:bg-charcoal disabled:opacity-40",
    default: "border-[1.5px] border-ink-15 bg-raised text-ink hover:bg-wash disabled:opacity-40",
    quiet: "text-granite hover:text-ink hover:bg-wash",
  }[variant];
  return (
    <button type={type} title={title} onClick={onClick} disabled={disabled} className={`${base} ${styles}`}>
      {children}
    </button>
  );
}

/* ── Empty / Spinner / Error ── */

export function Empty({ children }: { children: ReactNode }) {
  return <p className="px-4 py-8 text-center text-sm text-granite">{children}</p>;
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 px-4 py-8" role="status">
      <svg className="size-4 animate-spin text-clay" viewBox="0 0 24 24" fill="none">
        <circle cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" strokeDasharray="62.8" strokeDashoffset="20" strokeLinecap="round" />
      </svg>
      <span className="text-sm text-granite">{label}&hellip;</span>
    </div>
  );
}

export function ErrorNote({ error }: { error: string }) {
  return (
    <div role="alert" className="flex items-start gap-2 rounded-control border border-refused-20 bg-refused-5 px-3 py-2 text-xs text-refused">
      <Icon name="alert" className="mt-0.5 size-3.5 shrink-0" />
      {error}
    </div>
  );
}

/* ── Stat ── */

export function Stat({
  label,
  value,
  tone = "default",
  hint,
}: {
  label: string;
  value: ReactNode;
  tone?: "default" | "good" | "warn" | "bad";
  hint?: string;
}) {
  const tones = {
    default: "text-ink",
    good: "text-calculated",
    warn: "text-assumed",
    bad: "text-refused",
  };
  return (
    <div title={hint} className="px-4 py-3">
      <dt className="text-[11px] font-semibold uppercase tracking-wide text-granite">{label}</dt>
      <dd className={`mt-0.5 text-lg font-semibold tabular-nums ${tones[tone]}`}>{value}</dd>
    </div>
  );
}

/* ── Mono ── */

export function Mono({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-detail bg-ink-5 px-1 py-0.5 font-mono text-[11px] text-granite">
      {children}
    </code>
  );
}
