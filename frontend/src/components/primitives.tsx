/**
 * The small vocabulary every screen is built from.
 *
 * The provenance label is the one piece that matters: wherever a figure is
 * shown, it is shown with how it was arrived at. A component that renders a
 * number without one would be a bug, not a style choice.
 */

import type { ReactNode } from "react";
import type { CheckStatus, FieldStatus } from "../lib/types";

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
    <section
      className={`rounded-lg border border-slate-200 bg-white shadow-sm ${className}`}
    >
      {(title || right) && (
        <header className="flex items-start justify-between gap-4 border-b border-slate-150 px-4 py-3">
          <div>
            {title && (
              <h2 className="text-sm font-semibold text-ink">{title}</h2>
            )}
            {subtitle && (
              <p className="mt-0.5 text-xs text-slate-500">{subtitle}</p>
            )}
          </div>
          {right}
        </header>
      )}
      {children}
    </section>
  );
}

const FIELD_STATUS: Record<
  FieldStatus,
  { label: string; className: string; title: string }
> = {
  verified: {
    label: "verified",
    className: "bg-emerald-50 text-emerald-800 ring-emerald-200",
    title:
      "The quoted sentence was found on the cited page and the number is inside it.",
  },
  failed: {
    label: "rejected",
    className: "bg-red-50 text-red-800 ring-red-200",
    title:
      "The gate could not confirm this reading, so it reaches no output.",
  },
  missing: {
    label: "not found",
    className: "bg-slate-100 text-slate-600 ring-slate-200",
    title: "No value was found on the pages read. Nothing was invented.",
  },
  conflicted: {
    label: "conflicted",
    className: "bg-amber-50 text-amber-800 ring-amber-200",
    title: "Sources disagree. The field is withheld until a person chooses.",
  },
  pending: {
    label: "pending",
    className: "bg-slate-100 text-slate-600 ring-slate-200",
    title: "Extracted, but the gate has not run yet.",
  },
};

export function StatusChip({ status }: { status: FieldStatus }) {
  const spec = FIELD_STATUS[status] ?? FIELD_STATUS.pending;
  return (
    <span
      title={spec.title}
      className={`inline-flex items-center rounded px-1.5 py-0.5 text-[11px] font-medium ring-1 ring-inset ${spec.className}`}
    >
      {spec.label}
    </span>
  );
}

const CHECK_STATUS: Record<CheckStatus, { label: string; className: string }> = {
  pass: { label: "PASS", className: "bg-emerald-50 text-emerald-800 ring-emerald-200" },
  fail: { label: "FAIL", className: "bg-red-50 text-red-800 ring-red-200" },
  conditional: {
    label: "CONDITIONAL",
    className: "bg-amber-50 text-amber-800 ring-amber-200",
  },
  manual_review: {
    label: "MANUAL REVIEW",
    className: "bg-slate-100 text-slate-700 ring-slate-300",
  },
  blocked: { label: "BLOCKED", className: "bg-red-50 text-red-800 ring-red-200" },
};

export function CheckBadge({ status }: { status: CheckStatus }) {
  const spec = CHECK_STATUS[status] ?? CHECK_STATUS.manual_review;
  return (
    <span
      className={`inline-flex items-center rounded px-2 py-0.5 text-[11px] font-semibold tracking-wide ring-1 ring-inset ${spec.className}`}
    >
      {spec.label}
    </span>
  );
}

export type Provenance = "extracted" | "calculated" | "assumed" | "draft";

const PROVENANCE: Record<
  Provenance,
  { label: string; className: string; title: string }
> = {
  extracted: {
    label: "EXTRACTED FACT",
    className: "text-extracted",
    title:
      "Read from a named document on a named page, and confirmed against that page before it was allowed in.",
  },
  calculated: {
    label: "SYSTEM CALCULATION",
    className: "text-calculated",
    title:
      "Computed in exact decimal arithmetic from verified facts. No model was involved.",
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
    <span
      title={spec.title}
      className={`text-[10px] font-semibold tracking-wider ${spec.className}`}
    >
      {spec.label}
    </span>
  );
}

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
  const styles = {
    primary:
      "bg-ink text-white hover:bg-slate-700 disabled:bg-slate-300 disabled:text-slate-500",
    default:
      "border border-slate-300 bg-white text-ink hover:bg-slate-50 disabled:text-slate-400",
    quiet: "text-slate-600 hover:text-ink hover:bg-slate-100",
  }[variant];
  return (
    <button
      type={type}
      title={title}
      onClick={onClick}
      disabled={disabled}
      className={`rounded px-3 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed ${styles}`}
    >
      {children}
    </button>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <p className="px-4 py-8 text-center text-sm text-slate-500">{children}</p>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <p className="px-4 py-8 text-center text-sm text-slate-500" role="status">
      {label}&hellip;
    </p>
  );
}

export function ErrorNote({ error }: { error: string }) {
  return (
    <div
      role="alert"
      className="rounded border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-800"
    >
      {error}
    </div>
  );
}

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
      <dt className="text-[11px] uppercase tracking-wide text-slate-500">
        {label}
      </dt>
      <dd className={`mt-0.5 text-lg font-semibold tabular-nums ${tones[tone]}`}>
        {value}
      </dd>
    </div>
  );
}

export function Mono({ children }: { children: ReactNode }) {
  return (
    <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px] text-slate-700">
      {children}
    </code>
  );
}
