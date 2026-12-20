import { useCallback, useEffect, useState } from "react";
import {
  NavLink,
  Navigate,
  Route,
  Routes,
  useLocation,
  useParams,
} from "react-router-dom";
import { api } from "./lib/api";
import { useTheme } from "./lib/theme";
import { SignedIn, useSession } from "./lib/session";
import type { RunRow, RunSummary } from "./lib/types";
import { ErrorNote, Icon, ProspectMark } from "./components/primitives";
import { LandingPage } from "./pages/LandingPage";
import { Documents } from "./pages/Documents";
import { Extraction } from "./pages/Extraction";
import { Conflicts } from "./pages/Conflicts";
import { Calculations } from "./pages/Calculations";
import { Decision } from "./pages/Decision";
import { Policy } from "./pages/Policy";
import { Outputs } from "./pages/Outputs";
import { Audit } from "./pages/Audit";
import { Scorecard } from "./pages/Scorecard";
import { Research } from "./pages/Research";

const SCREENS: readonly { to: string; label: string; icon: string; aside?: boolean }[] = [
  { to: "documents", label: "Documents", icon: "file" },
  { to: "extraction", label: "Extraction", icon: "search" },
  { to: "conflicts", label: "Conflicts", icon: "compare" },
  { to: "calculations", label: "Calculations", icon: "calc" },
  { to: "policy", label: "Policy", icon: "shield" },
  { to: "decision", label: "Decision support", icon: "target" },
  { to: "outputs", label: "Outputs", icon: "table" },
  { to: "audit", label: "Audit", icon: "history" },
  { to: "scorecard", label: "Scorecard", icon: "check" },
  { to: "research", label: "IPO Research", icon: "bolt", aside: true },
];

export default function App() {
  return (
    <SignedIn>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/runs/:runId/*" element={<Workspace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </SignedIn>
  );
}

/* ━━ Workspace ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ */

function Workspace() {
  const { runId = "" } = useParams();
  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [guide, setGuide] = useState(false);
  const { theme, toggle } = useTheme();
  const location = useLocation();
  const activeScreen = location.pathname.split("/").pop() || "documents";

  const refresh = useCallback(() => {
    api.get<RunSummary>(`/api/runs/${runId}/summary`)
      .then((body) => { setSummary(body); setError(null); })
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  useEffect(refresh, [refresh]);

  return (
    <div className="min-h-screen">
      {/* Header */}
      <header className="border-b border-ink-10 bg-ink text-canvas">
        <div className="mx-auto flex max-w-[1500px] flex-wrap items-center justify-between gap-4 px-6 py-3">
          <div className="flex items-center gap-3">
            <a href="/" className="text-canvas transition hover:opacity-80" aria-label="Back to home">
              <ProspectMark className="size-7 text-canvas" />
            </a>
            <div>
              <a href="/" className="text-xs text-taupe hover:text-canvas transition">Prospect</a>
              <h1 className="text-base font-semibold">{summary?.issuer || runId}</h1>
              <p className="mt-0.5 text-[11px] text-taupe">
                <span className="font-mono">{runId}</span>
                {summary && (
                  <> &middot; policy {summary.policy_version} <span className="font-mono">{summary.policy_hash}</span> &middot; model {summary.model_name || "not recorded"}</>
                )}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            {summary && (
              <p title={summary.chain.detail} className={`text-[11px] ${summary.chain.intact ? "text-calculated" : "text-refused"}`}>
                {summary.chain.intact ? `audit chain intact (${summary.chain.length})` : `audit chain broken at event ${summary.chain.broken_at}`}
              </p>
            )}
            <button onClick={() => setGuide(true)} title="User guide" className="grid size-8 place-items-center rounded-full border border-canvas-20 text-taupe transition hover:bg-canvas-10 hover:text-canvas">
              <Icon name="help" className="size-3.5" />
            </button>
            <ThemeToggle theme={theme} toggle={toggle} light />
            <Person light />
          </div>
        </div>
      </header>

      {/* Nav */}
      <nav className="sticky top-0 z-10 border-b border-ink-10 bg-paper backdrop-blur">
        <ol className="mx-auto flex max-w-[1500px] gap-0.5 overflow-x-auto px-6">
          {SCREENS.map((screen, index) => (
            <li key={screen.to} className={screen.aside ? "ml-2 border-l border-ink-10 pl-2" : undefined}>
              <NavLink
                to={screen.to}
                title={screen.aside ? "An optional feature, not a step in the appraisal" : undefined}
                className={({ isActive }) =>
                  `inline-flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium transition ${
                    isActive ? "border-clay text-ink" : "border-transparent text-granite hover:text-ink"
                  }`
                }
              >
                <Icon name={screen.icon} className="size-3.5" />
                <span className="hidden sm:inline">{screen.label}</span>
                <span className="font-mono text-[10px] text-taupe sm:hidden">{screen.aside ? "·" : index + 1}</span>
                <WorkspaceBadge screen={screen.to} summary={summary} />
              </NavLink>
            </li>
          ))}
        </ol>
      </nav>

      {/* Content */}
      <main className="mx-auto max-w-[1500px] px-6 py-6">
        {error && <ErrorNote error={error} />}
        {summary && <Origin run={summary.run} />}
        <Routes>
          <Route index element={<Navigate to="documents" replace />} />
          <Route path="documents" element={<Documents runId={runId} onChange={refresh} />} />
          <Route path="extraction" element={<Extraction runId={runId} onChange={refresh} />} />
          <Route path="conflicts" element={<Conflicts runId={runId} onChange={refresh} />} />
          <Route path="calculations" element={<Calculations runId={runId} />} />
          <Route path="policy" element={<Policy runId={runId} onChange={refresh} />} />
          <Route path="decision" element={<Decision runId={runId} onChange={refresh} />} />
          <Route path="outputs" element={<Outputs runId={runId} onChange={refresh} />} />
          <Route path="audit" element={<Audit runId={runId} />} />
          <Route path="scorecard" element={<Scorecard runId={runId} />} />
          <Route path="research" element={<Research runId={runId} />} />
        </Routes>
      </main>

      {guide && <UserGuide screen={activeScreen} onClose={() => setGuide(false)} />}
    </div>
  );
}

/* ━━ Shared components ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ */

function Origin({ run }: { run: RunRow }) {
  if (run.data_origin === "none") return null;
  const seeded = run.data_origin !== "model";
  return (
    <p className={`mb-4 rounded-control border px-4 py-2.5 text-xs ${
      seeded ? "border-assumed-25 bg-assumed-5 text-assumed" : "border-ink-10 bg-paper text-granite"
    }`}>
      {run.data_origin === "seeded"
        ? "Seeded case: the figures were read by hand and passed through the same checks. No AI read these documents."
        : run.data_origin === "mixed"
          ? "Mixed case: some figures were read by hand and some by the model. Each field names its reader."
          : `Read live by ${run.model_name || "the model"}.`}{" "}
      {run.decision_date
        ? `Only documents public by ${run.decision_date} are used.`
        : "No decision date is set, so documents from any date are used."}
    </p>
  );
}

function Person({ light, className }: { light?: boolean; className?: string }) {
  const { user, leave } = useSession();
  return (
    <p className={`text-[11px] ${light ? "text-taupe" : "text-granite"} ${className ?? ""}`}>
      {user.name}, {user.role}
      <button onClick={leave} className="ml-2 underline underline-offset-2 transition hover:text-ink">
        Sign out
      </button>
    </p>
  );
}

function ThemeToggle({ theme, toggle, light }: { theme: string; toggle: () => void; light?: boolean }) {
  return (
    <button
      onClick={toggle}
      title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}
      className={`grid size-8 place-items-center rounded-full border transition ${
        light ? "border-canvas-20 text-taupe hover:bg-canvas-10 hover:text-canvas" : "border-ink-10 text-granite hover:bg-wash hover:text-ink"
      }`}
    >
      <Icon name={theme === "dark" ? "sun" : "moon"} className="size-3.5" />
    </button>
  );
}

function WorkspaceBadge({ screen, summary }: { screen: string; summary: RunSummary | null }) {
  if (!summary) return null;
  const counts: Record<string, number> = {
    documents: summary.run.documents,
    extraction: summary.facts,
    conflicts: summary.run.open_conflicts,
    calculations: summary.metrics_computed,
    policy: Object.values(summary.checks).reduce((a, b) => a + (b ?? 0), 0),
    audit: summary.run.audit_events,
  };
  const value = counts[screen];
  if (value === undefined) return null;
  const urgent = screen === "conflicts" && value > 0;
  return (
    <span className={`rounded-full px-1.5 text-[10px] tabular-nums ${
      urgent ? "bg-assumed-15 text-assumed" : "bg-ink-5 text-granite"
    }`}>
      {value}
    </span>
  );
}

/* ━━ User Guide ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ */

const SCREEN_GUIDES: Record<string, { title: string; subtitle: string; sections: { heading: string; items: string[] }[] }> = {
  documents: {
    title: "Documents",
    subtitle: "Register and classify source files",
    sections: [
      { heading: "What this screen does", items: [
        "Register IPO source documents — RHP, exchange filings, price-band ads, investment policy, templates.",
        "Each file is stored by its SHA-256 checksum, so uploading the same file twice is recognised automatically.",
        "Documents are classified by type, source hierarchy rank and confidentiality level.",
      ]},
      { heading: "How to use it", items: [
        "Click \"Upload files\" to register new documents, or use \"Load bundled case\" for the demo data.",
        "The source hierarchy (1–6) determines which document wins when two sources disagree on the same field.",
        "Confidentiality controls who can see a document's contents — public, internal, confidential, or restricted.",
      ]},
      { heading: "What happens next", items: [
        "Once documents are registered, go to Extraction to run the AI reader against the parsed pages.",
      ]},
    ],
  },
  extraction: {
    title: "Extraction",
    subtitle: "Run the AI reader, then review every proposed value",
    sections: [
      { heading: "What this screen does", items: [
        "The AI reader (Groq or Gemini) extracts ~62 fields from the RHP — financials, issue details, risk factors.",
        "Each proposed value comes with a page number, quoted sentence and confidence score.",
        "The verification gate checks every value against its cited page before it can enter any output.",
      ]},
      { heading: "How to use it", items: [
        "Click \"Run extraction\" to start. The reader processes fields one by one — this takes a few minutes.",
        "Filter by status: verified (gate passed), rejected (gate failed), not found, or pending.",
        "Click any field to see the source page on the right — the quoted sentence is highlighted.",
        "If a value is wrong, click \"Correct\" to record your correction with a rationale.",
      ]},
      { heading: "Design principle", items: [
        "No number without a source page reference. The gate enforces this — unverified values are blocked.",
        "Critical fields are read twice by independent models. Disagreement goes to the exception report.",
      ]},
    ],
  },
  conflicts: {
    title: "Conflicts",
    subtitle: "Where sources disagree, the reviewer decides",
    sections: [
      { heading: "What this screen does", items: [
        "When two documents give different values for the same field, both are shown here.",
        "The system never picks — a human must choose and record why.",
      ]},
      { heading: "How to use it", items: [
        "Each conflict shows both values, their source documents and page references.",
        "Select the value you trust, type a brief rationale, and confirm.",
        "The decision is stamped with your name and timestamp in the audit trail.",
      ]},
      { heading: "Design principle", items: [
        "No silent choice between conflicting sources. Every resolution is attributable.",
      ]},
    ],
  },
  calculations: {
    title: "Calculations",
    subtitle: "Deterministic metrics with full formula lineage",
    sections: [
      { heading: "What this screen does", items: [
        "Computes financial metrics from verified fields — P/E, EV/EBITDA, margins, growth rates, market cap.",
        "All arithmetic uses Python Decimal — no floating-point, no rounding surprises.",
        "Every metric shows its formula, input fields, and the source page of each input.",
      ]},
      { heading: "How to use it", items: [
        "Metrics compute automatically from verified extraction data.",
        "Click any metric to expand its formula lineage — trace each input back to the source.",
        "Blocked metrics (division by zero, missing inputs) show an explicit reason.",
      ]},
      { heading: "Design principle", items: [
        "No calculation inside the language model. All arithmetic is deterministic Python code.",
      ]},
    ],
  },
  policy: {
    title: "Policy",
    subtitle: "Configurable rules with clause references",
    sections: [
      { heading: "What this screen does", items: [
        "Runs 7 mandatory investment policy checks — rating, market cap, profitability, free float, holding limits, concentration, stop-loss.",
        "Each check shows the rule, threshold, actual value, clause reference and outcome.",
        "Outcomes: PASS, FAIL, CONDITIONAL, MANUAL REVIEW, or BLOCKED.",
      ]},
      { heading: "How to use it", items: [
        "Policy checks run automatically when sufficient data is available.",
        "MANUAL REVIEW items require your sign-off before outputs can be released.",
        "The policy version hash is stamped on every result — if the policy changes, checks must re-run.",
      ]},
      { heading: "Design principle", items: [
        "No automated conclusion when policy information is uncertain. The system flags, the committee decides.",
      ]},
    ],
  },
  decision: {
    title: "Decision Support",
    subtitle: "Surface review questions without replacing the committee",
    sections: [
      { heading: "What this screen does", items: [
        "Surfaces business strengths, financial risks, disclosure concerns, valuation considerations and missing evidence.",
        "Organises review items for the analyst and the Investment Committee.",
      ]},
      { heading: "How to use it", items: [
        "Review items are grouped by category — financials, disclosure, valuation, policy.",
        "Each item links to the relevant extraction field or policy check.",
        "The recommendation field is always empty — it belongs to the Investment Committee.",
      ]},
      { heading: "Design principle", items: [
        "The system must not make, approve or execute an investment decision.",
      ]},
    ],
  },
  outputs: {
    title: "Outputs",
    subtitle: "Generate the review pack from verified evidence",
    sections: [
      { heading: "What this screen does", items: [
        "Generates four deliverables: IPO Working (Excel), IC Note (Word/PDF), Exception Report, Audit Trail.",
        "Each output is versioned — regenerating after edits creates v2, never overwrites v1.",
        "The Python↔Excel reconciler checks every formula cell matches before release.",
      ]},
      { heading: "How to use it", items: [
        "Click \"Generate\" to create the output pack from the current verified data.",
        "Download individual files or the complete pack.",
        "Outputs stay in Draft status until a reviewer approves them for release.",
      ]},
    ],
  },
  audit: {
    title: "Audit Trail",
    subtitle: "Trace every action with hash chain integrity",
    sections: [
      { heading: "What this screen does", items: [
        "Records every system and reviewer action — extractions, corrections, approvals, generations.",
        "Each event carries a hash of the previous event, forming a tamper-evident chain.",
        "Export the full trail as CSV for compliance records.",
      ]},
      { heading: "How to use it", items: [
        "Scroll the timeline to see every action in chronological order.",
        "The chain integrity indicator in the header shows whether the chain is intact.",
        "Filter by event type, user, or date range.",
      ]},
    ],
  },
  scorecard: {
    title: "Scorecard",
    subtitle: "Measure extraction accuracy, traceability and completeness",
    sections: [
      { heading: "What this screen does", items: [
        "Evaluates the system against six criteria: extraction accuracy, numerical reconciliation, source traceability, policy coverage, output completeness, reviewability.",
        "Compares extracted values against hand-annotated reference data when available.",
      ]},
      { heading: "How to use it", items: [
        "Metrics update automatically as extraction and verification progress.",
        "Each criterion shows its current score and what would improve it.",
      ]},
    ],
  },
  research: {
    title: "IPO Research",
    subtitle: "Optional retrieval-augmented research",
    sections: [
      { heading: "What this screen does", items: [
        "An optional feature for free-text queries against the registered documents.",
        "Uses lexical or dense retrieval to find relevant passages.",
        "Not part of the core appraisal — extraction, verification and policy do not depend on it.",
      ]},
      { heading: "How to enable it", items: [
        "Set RAG_ENABLED=true in .env and restart the backend.",
        "Dense retrieval also needs RAG_DENSE_ENABLED and an embedding provider.",
      ]},
    ],
  },
};

const GENERAL_GUIDE = {
  heading: "Design principles",
  items: [
    "No number without a source page reference.",
    "No calculation inside the language model — all arithmetic is deterministic Python.",
    "No silent choice between conflicting sources — the reviewer decides.",
    "No automated conclusion when policy information is uncertain.",
  ],
};

function UserGuide({ screen, onClose }: { screen: string; onClose: () => void }) {
  const guide = SCREEN_GUIDES[screen] || SCREEN_GUIDES.documents;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50" onClick={onClose}>
      <div
        onClick={(e) => e.stopPropagation()}
        className="m-4 max-h-[85dvh] w-full max-w-2xl overflow-auto rounded-stadium border border-ink-10 bg-canvas p-6 text-ink shadow-paper animate-slide-up sm:p-8"
      >
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="flex items-center gap-2 text-sm font-bold uppercase tracking-[.04em] text-clay">
            <span className="size-2 rounded-full bg-signal" />
            {guide.title}
          </p>
          <h2 className="mt-2 text-subhead font-medium tracking-tight">{guide.subtitle}</h2>
        </div>
        <button
          autoFocus
          type="button"
          aria-label="Close guide"
          onClick={onClose}
          className="grid size-10 shrink-0 place-items-center rounded-full border border-ink-10 transition hover:bg-wash"
        >
          <Icon name="close" className="size-4" />
        </button>
      </div>

      <div className="mt-6 space-y-6">
        {guide.sections.map((section) => (
          <div key={section.heading}>
            <h3 className="text-sm font-bold text-ink">{section.heading}</h3>
            <ul className="mt-2 space-y-1.5">
              {section.items.map((item) => (
                <li key={item} className="flex gap-2 text-sm leading-relaxed text-granite">
                  <Icon name="check" className="mt-1 size-3.5 shrink-0 text-clay" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
        <div>
          <h3 className="text-sm font-bold text-ink">{GENERAL_GUIDE.heading}</h3>
          <ul className="mt-2 space-y-1.5">
            {GENERAL_GUIDE.items.map((item) => (
              <li key={item} className="flex gap-2 text-sm leading-relaxed text-granite">
                <Icon name="check" className="mt-1 size-3.5 shrink-0 text-clay" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="mt-8 border-t border-ink-10 pt-4">
        <p className="text-xs text-taupe">
          PROSPECT · AUreka 2026 · AU Small Finance Bank · Use Case 2.
          This is an illustrative prototype with demo data, not a live investing service.
        </p>
      </div>
    </div></div>
  );
}
