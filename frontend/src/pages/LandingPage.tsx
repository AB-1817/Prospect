import { useCallback, useEffect, useRef, useState } from "react";
import type { KeyboardEvent, ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import { useTheme } from "../lib/theme";
import { useSession } from "../lib/session";
import type { RunRow } from "../lib/types";
import { Icon, ProspectMark, ErrorNote, Spinner } from "../components/primitives";

/* ── Layout helpers ── */

const frame = "mx-auto w-full max-w-7xl px-5 sm:px-8 lg:px-12";
const sectionPad = "py-14 md:py-24";

/* ── Shared tiny components ── */

function Eyebrow({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-center gap-2 text-sm leading-none font-bold tracking-[.04em] uppercase">
      <span className="size-2 shrink-0 rounded-full bg-signal" />
      {children}
    </p>
  );
}

function Heading({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <h2 className={`text-[1.875rem] leading-[1.1] font-medium tracking-[-0.02em] md:text-section ${className}`}>{children}</h2>;
}

function Intro({ label, title, children }: { label: string; title: string; children?: ReactNode }) {
  return (
    <div className="grid gap-4 md:grid-cols-[1.2fr_1fr] md:items-end md:gap-12">
      <div>
        <Eyebrow>{label}</Eyebrow>
        <Heading className="mt-4 max-w-xl">{title}</Heading>
      </div>
      {children && <p className="max-w-md text-lg leading-snug text-granite md:justify-self-end">{children}</p>}
    </div>
  );
}

function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "verified" | "review" | "dark" }) {
  const cls = tone === "verified" ? "bg-canvas text-ink" : tone === "review" ? "bg-wash text-clay" : tone === "dark" ? "bg-ink text-canvas" : "bg-bone text-granite";
  return (
    <span className={`inline-flex w-fit items-center gap-1 rounded-full px-2.5 py-1 text-xs leading-tight font-bold ${cls}`}>
      {tone === "verified" && <Icon name="check" className="size-3" />}
      {children}
    </span>
  );
}

function Action({ children, href, onClick, variant = "primary", icon = "arrow" }: { children: ReactNode; href?: string; onClick?: () => void; variant?: "primary" | "secondary" | "light" | "darkOutline"; icon?: string }) {
  const base = "inline-flex min-h-11 w-fit items-center justify-center gap-2.5 rounded-control border-[1.5px] px-5 py-2 text-base leading-tight font-medium tracking-tight transition-colors active:scale-[.98]";
  const styles = variant === "secondary" ? "border-ink bg-raised text-ink hover:bg-wash" : variant === "light" ? "border-canvas bg-canvas text-ink hover:bg-wash" : variant === "darkOutline" ? "border-canvas text-canvas hover:bg-charcoal" : "border-ink bg-ink text-canvas hover:bg-charcoal";
  const content = <>{children}<Icon name={icon} className="size-4" /></>;
  return href ? <a href={href} className={`${base} ${styles}`}>{content}</a> : <button type="button" onClick={onClick} className={`${base} ${styles}`}>{content}</button>;
}

function Brand({ light = false }: { light?: boolean }) {
  return (
    <div className={`inline-flex min-h-11 w-fit items-center gap-2.5 ${light ? "text-canvas" : "text-ink"}`}>
      <ProspectMark className="size-9" />
      <span>
        <span className="block text-xl leading-none font-bold tracking-tight">PROSPECT</span>
        <span className={`mt-1 block text-xs leading-none font-bold tracking-wide ${light ? "text-taupe" : "text-granite"}`}>IPO INTELLIGENCE PLATFORM</span>
      </span>
    </div>
  );
}

function FooterLinks({ title, links }: { title: string; links: readonly (readonly [string, string])[] }) {
  return (
    <div>
      <p className="text-sm font-bold tracking-wide text-taupe uppercase">{title}</p>
      <div className="flex flex-col">
        {links.map(([label, id]) => <a key={id} href={`#${id}`} className="inline-flex min-h-11 w-fit items-center text-sm hover:underline">{label}</a>)}
      </div>
    </div>
  );
}

/* ── Tab keyboard handler ── */

function tabKeys(event: KeyboardEvent<HTMLButtonElement>, index: number, length: number, change: (n: number) => void, prefix: string) {
  const next = event.key === "ArrowRight" || event.key === "ArrowDown" ? (index + 1) % length : event.key === "ArrowLeft" || event.key === "ArrowUp" ? (index + length - 1) % length : event.key === "Home" ? 0 : event.key === "End" ? length - 1 : -1;
  if (next < 0) return;
  event.preventDefault();
  change(next);
  document.getElementById(`${prefix}-${next}`)?.focus();
}

/* ── Data ── */

const nav = [["Platform", "platform"], ["Capabilities", "capabilities"], ["Workflow", "workflow"], ["Governance", "governance"], ["About", "about"]] as const;

const metrics = [
  { name: "Restated profit after tax", short: "Profit after tax", value: "508.80", prior: "727.57", page: 329 },
  { name: "Revenue from operations", short: "Revenue", value: "3,626.48", prior: "4,690.80", page: 329 },
  { name: "Net worth", short: "Net worth", value: "5,531.59", prior: "4,901.38", page: 428 },
];

const problems = [
  ["Scattered disclosures", "Key terms and figures are spread across hundreds of pages and supporting documents."],
  ["Fragmented evidence", "The same figure can appear in different sections, formats and reporting periods."],
  ["Manual reconciliation", "Analysts compare disclosures, validate numbers and resolve discrepancies by hand."],
  ["Policy complexity", "Eligibility, issuer limits and exposure conditions require careful interpretation."],
  ["Audit accountability", "Every material figure needs traceable evidence and an accountable reviewer."],
];

const stages: { name: string; verb: string; detail: string; icon: string }[] = [
  { name: "Ingest", verb: "Register sources", detail: "Register IPO documents with their versions, sources and confidentiality classifications.", icon: "file" },
  { name: "Parse", verb: "Read documents", detail: "Extract text, tables and scanned content while retaining document and page references.", icon: "stack" },
  { name: "Route", verb: "Find evidence", detail: "Locate the relevant sections and supporting passages for each field under review.", icon: "route" },
  { name: "Extract", verb: "Propose fields", detail: "Identify structured issuer, financial, issue and risk information from the relevant disclosures.", icon: "search" },
  { name: "Verify", verb: "Match to source", detail: "Validate each proposed value against its evidence, reporting period and unit.", icon: "check" },
  { name: "Reconcile", verb: "Compare sources", detail: "Surface conflicting sources without silently choosing between them. Preserve the reviewer's decision and rationale.", icon: "compare" },
  { name: "Compute & Test", verb: "Apply rules", detail: "Calculate financial metrics deterministically and test applicable internal investment policy rules.", icon: "calc" },
  { name: "Generate", verb: "Prepare drafts", detail: "Produce the IPO Working, draft IC Note, exception report and audit trail from the same reviewed evidence.", icon: "table" },
];

const modules: { name: string; icon: string; title: string; description: string; tags: string[] }[] = [
  { name: "IPO Dashboard", icon: "grid", title: "See what needs attention next.", description: "Track active IPO cases, processing progress, document readiness, exceptions, policy checks and pending reviewer actions in one place.", tags: ["Case readiness", "Reviewer actions"] },
  { name: "Document Ingestion", icon: "file", title: "Know exactly what went in.", description: "Register RHPs and prospectuses, anchor disclosures, exchange filings, rating rationales, price-band ads, policies, exposure records and supporting data.", tags: ["Version history", "Source register"] },
  { name: "Extraction & Evidence", icon: "search", title: "Inspect the evidence behind a value.", description: "Review extracted financial data by period and unit. Follow each value to its source page and inspect its verification outcome, confidence and exceptions.", tags: ["Page references", "Verification"] },
  { name: "Conflicts & Reconciliation", icon: "compare", title: "Make the discrepancy visible.", description: "Compare conflicting values and their source authority. Reviewers select the supported value and record why.", tags: ["Source comparison", "Recorded rationale"] },
  { name: "Financial Calculations", icon: "calc", title: "See how each metric was calculated.", description: "Review revenue growth, profitability, margins, EPS, leverage, valuation multiples, peer comparisons and anchor participation.", tags: ["Deterministic formulas", "Input lineage"] },
  { name: "Decision Support", icon: "target", title: "Bring the review questions into focus.", description: "Surface business strengths, financial risks, disclosure concerns, valuation considerations, missing evidence and analyst review items.", tags: ["Review agenda", "No automated recommendation"] },
  { name: "Policy & Exposure", icon: "shield", title: "Read the rule alongside the result.", description: "Inspect the rule, threshold, actual value, utilisation and headroom. Results distinguish PASS, FAIL, CONDITIONAL, MANUAL REVIEW and MONITORED.", tags: ["Policy version", "Exposure headroom"] },
  { name: "Outputs", icon: "table", title: "Prepare a consistent review pack.", description: "Generate the Excel IPO Working, Word/PDF IC Note draft, Exception Report and Audit Trail.", tags: ["Versioned drafts", "Controlled release"] },
  { name: "Audit Trail", icon: "history", title: "Reconstruct how a figure changed.", description: "Trace original values, reviewer corrections, rationale, user identity, timestamps, policy and output versions.", tags: ["Original values retained", "Reviewer attribution"] },
  { name: "Evaluation & Quality", icon: "check", title: "Measure the work, not the hype.", description: "Evaluate extraction accuracy, numerical reconciliation, source traceability, policy coverage, output completeness and reviewability.", tags: ["Evaluation criteria", "No benchmark claims"] },
];

const outputData = [
  { name: "IPO Working", type: "Excel", icon: "table", description: "A structured workbook with financial inputs, formulas and source references." },
  { name: "IC Note", type: "Word / PDF", icon: "file", description: "A review-ready draft with issuer context, calculations and open questions." },
  { name: "Exception Report", type: "Review register", icon: "alert", description: "An explicit record of open discrepancies and missing evidence." },
  { name: "Audit Trail", type: "Activity record", icon: "history", description: "Attributable history of changes, decisions, versions and releases." },
];

const layers = [
  ["01", "AI Layer", "Reads and proposes", "Identifies information, extracts fields and drafts explanations from relevant source material.", "search"],
  ["02", "Deterministic Layer", "Verifies and calculates", "Checks evidence, validates periods and units, calculates metrics and evaluates configurable policy rules.", "calc"],
  ["03", "Human Layer", "Reviews and decides", "Investigates exceptions, corrects values, resolves conflicts and approves outputs. People retain control of the decision.", "person"],
] as const;

const governance = [
  ["Human approval", "Reviewers resolve exceptions and approve outputs. The committee retains the decision."],
  ["Authenticated actions", "Reviewer identity, timestamps and rationale are recorded with corrections and approvals."],
  ["Confidentiality-aware intake", "Document classifications distinguish restricted issuer material from confidential internal records."],
  ["Original records retained", "Original source records are immutable; reviewer corrections are recorded separately."],
  ["Versioned outputs", "Each working paper retains its version, evidence references and applicable policy version."],
  ["Controlled release", "Draft, approved and released states are distinct. Unresolved exceptions remain visible."],
];

const caseName = "Tonbo Imaging India Limited";

const rail = [["grid", "Case overview"], ["file", "Documents"], ["search", "Evidence"], ["shield", "Policy"]] as const;

const docs: readonly (readonly [string, string, string])[] = [
  ["Red Herring Prospectus", "Issuer source \u00b7 Printed page references", "Parsed"],
  ["Exchange price-band filing", "Exchange source \u00b7 Compared with the price-band ads", "Parsed"],
  ["Price-band advertisements", "Newspaper scans \u00b7 OCR readings checked at the same gate", "Parsed"],
  ["Investment policy", "Confidential \u00b7 Contents not shown in this preview", "Registered"],
];

const checks: readonly (readonly [string, string, string])[] = [
  ["Credit rating", "BBB+ stable clears the rating floor, but applies to bank facilities, not the subscribed instrument.", "CONDITIONAL"],
  ["Free-float check", "The required post-issue promoter holding was not stated.", "MANUAL REVIEW"],
];

/* ── Sub-components ── */

function SourcePage({ selected, compact = false }: { selected: number; compact?: boolean }) {
  const activeMetric = metrics[selected];
  const rows = metrics.filter((m) => m.page === activeMetric.page);
  return (
    <div className={`min-w-0 border border-ink-10 bg-paper ${compact ? "rounded-detail p-3" : "rounded-control p-4 sm:p-6"}`}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-ink-10 pb-2">
        <span className="flex items-center gap-1.5 text-sm font-bold"><Icon name="file" className="size-4" />Tonbo RHP</span>
        <Badge>Printed p. {activeMetric.page}</Badge>
      </div>
      <p className="mt-3 text-sm font-bold">{activeMetric.page === 329 ? "Restated consolidated financials" : "Net worth to NAV reconciliation"}</p>
      <p className="mt-0.5 text-sm text-granite">{compact ? "\u20B9 million" : `${caseName} \u00b7 \u20B9 million`}</p>
      <table className="mt-2 w-full text-left text-sm tabular-nums">
        <thead><tr className="border-b border-ink-10 text-granite"><th scope="col" className="p-1.5 font-medium">Particulars</th><th scope="col" className="p-1.5 text-right font-medium">FY26</th><th scope="col" className="p-1.5 text-right font-medium">FY25</th></tr></thead>
        <tbody>
          {rows.map((m) => (
            <tr key={m.name} className="border-b border-ink-10">
              <th scope="row" className={`border-l-2 p-1.5 ${m === activeMetric ? "border-signal font-bold" : "border-transparent font-medium text-granite"}`}>{compact ? m.short : m.name}</th>
              <td className={`p-1.5 text-right transition-colors ${m === activeMetric ? "bg-wash font-bold text-ink" : "text-granite"}`}>{m.value}</td>
              <td className={`p-1.5 text-right text-granite`}>{m.prior}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-3 flex items-center gap-1.5 text-sm text-granite"><Icon name="search" className="size-3.5" />Recreated excerpt &middot; Not the original PDF</p>
    </div>
  );
}

function ReviewList({ rows }: { rows: readonly (readonly [string, string, string])[] }) {
  return (
    <ul className="divide-y divide-ink-10">
      {rows.map(([title, subtitle, status]) => (
        <li key={title} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-3">
          <div><p className="font-bold">{title}</p><p className="text-sm text-granite">{subtitle}</p></div>
          <Badge tone={["Pending", "MANUAL REVIEW", "Open", "CONDITIONAL", "BLOCKED"].includes(status) ? "review" : status === "PASS" || status === "Parsed" ? "verified" : "neutral"}>{status}</Badge>
        </li>
      ))}
    </ul>
  );
}

function CasePreview({ mode, setMode, selected, select }: { mode: number; setMode: (n: number) => void; selected: number; select: (n: number) => void }) {
  return (
    <div className="min-w-0 overflow-hidden rounded-control border border-ink-10 bg-paper text-ink shadow-paper">
      <div className="flex min-h-11 items-center justify-between gap-2 border-b border-ink-10 bg-raised px-3 sm:px-4">
        <div className="flex items-center gap-2 text-sm font-bold"><ProspectMark className="size-5" /> Prospect Workspace</div>
        <Badge>Round 3 walkthrough</Badge>
      </div>
      <div className="grid sm:grid-cols-[46px_minmax(0,1fr)]">
        <div role="group" aria-label="Workspace preview views" className="flex border-b border-ink-10 bg-canvas sm:flex-col sm:border-r sm:border-b-0">
          {rail.map(([icon, label], i) => (
            <button key={label} type="button" title={label} aria-label={label} aria-pressed={mode === i} onClick={() => setMode(i)}
              className={`grid min-h-11 min-w-11 place-items-center transition-colors ${mode === i ? "bg-wash text-clay" : "text-granite hover:bg-wash"}`}>
              <Icon name={icon} className="size-[18px]" />
            </button>
          ))}
        </div>
        <div className="min-w-0 p-3 sm:min-h-[24rem] sm:p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div><p className="text-sm leading-none text-granite">IPO cases / IPO–026</p><h3 className="mt-1 text-xl leading-tight font-bold tracking-tight">{caseName}</h3></div>
            <Badge tone="review">In review</Badge>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-1.5 sm:grid-cols-4 lg:gap-2">
            {[["Source RHP", "554", "Pages"], ["Evidence", "03", "Fields shown"], ["Exception", "Float", "Not stated"], ["Policy", "02", "Checks shown"]].map(([label, value, state]) => (
              <div key={label} className="min-w-0 rounded-detail border border-ink-10 bg-raised p-2">
                <p className="text-sm leading-tight text-granite">{label}</p>
                <p className="mt-1 text-2xl leading-none font-bold tabular-nums">{value}</p>
                <p className={`mt-1 text-sm leading-tight ${state === "Not stated" ? "text-clay" : "text-granite"}`}>{state}</p>
              </div>
            ))}
          </div>
          <div key={mode} className="mt-4 animate-swap">
            {mode === 0 || mode === 2 ? (
              <>
                <div className="mb-2 flex items-center justify-between gap-2">
                  <p className="flex items-center gap-2 text-sm font-bold"><Icon name="search" className="size-4" />Evidence inspector</p>
                  <Badge tone="verified">Source linked</Badge>
                </div>
                <div className="grid gap-2 min-[540px]:grid-cols-[.9fr_1.1fr]">
                  <div className="rounded-detail border border-ink-10 bg-raised p-2">
                    {metrics.map((m, i) => (
                      <button key={m.name} type="button" aria-pressed={i === selected} onClick={() => select(i)}
                        className={`grid min-h-11 w-full grid-cols-[1fr_auto] items-center gap-1 rounded-detail border-l-2 px-1.5 text-left text-sm leading-tight transition-colors ${i === selected ? "border-signal bg-wash font-bold" : "border-transparent text-granite hover:bg-canvas"}`}>
                        <span>{m.short}</span><span className="tabular-nums">{m.value}</span>
                      </button>
                    ))}
                    <p className="px-1.5 pt-2 text-sm text-granite">FY2026 &middot; &#x20B9; million</p>
                  </div>
                  <SourcePage selected={selected} compact />
                </div>
              </>
            ) : mode === 1 ? (
              <ReviewList rows={docs} />
            ) : (
              <ReviewList rows={checks} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function ModuleVisual({ index, selected, select }: { index: number; selected: number; select: (n: number) => void }) {
  if (index === 2) return (
    <>
      <div role="group" aria-label="Extracted field" className="mb-3 flex flex-wrap gap-1">
        {metrics.map((m, i) => <button type="button" key={m.name} aria-pressed={i === selected} onClick={() => select(i)} className={`min-h-11 rounded-full px-3 text-sm font-bold ${i === selected ? "bg-ink text-canvas" : "bg-canvas hover:bg-wash"}`}>{m.short}</button>)}
      </div>
      <SourcePage selected={selected} />
      <p className="mt-3 text-sm text-granite">Verification: Value and period match &middot; Confidence: reviewer-confirmed in demo</p>
    </>
  );
  if (index === 1) return <ReviewList rows={docs} />;
  if (index === 3) return (
    <>
      <Badge tone="review">Illustrative comparison</Badge>
      <ReviewList rows={[["RHP v1 \u00b7 FY24 revenue", "\u20B91,248.60 crore \u00b7 p. 182 \u00b7 Restated consolidated financials", "Supported"], ["Exchange filing v1 \u00b7 FY24 revenue", "\u20B91,240.60 crore \u00b7 p. 3 \u00b7 Summary disclosure", "Compared"]]} />
      <p className="mt-3 rounded-detail bg-canvas p-3"><strong>Demo reviewer rationale:</strong> Use the restated consolidated table in the RHP; it matches the scope of the working paper.</p>
    </>
  );
  if (index === 4) return (
    <>
      <table className="w-full text-left text-sm tabular-nums"><thead><tr className="bg-canvas"><th scope="col" className="p-2">Input &middot; &#x20B9; crore</th><th scope="col" className="p-2 text-right">FY23</th><th scope="col" className="p-2 text-right">FY24</th></tr></thead><tbody>{metrics.map((m) => <tr key={m.name} className="border-b border-ink-10"><th scope="row" className="p-2 font-medium">{m.short}</th><td className="p-2 text-right">{m.prior}</td><td className="p-2 text-right">{m.value}</td></tr>)}</tbody></table>
      <div className="mt-4 rounded-detail border-l-2 border-signal bg-canvas p-3">
        <p className="font-bold">FY24 revenue growth</p>
        <p className="text-sm">Formula: (FY24 revenue &divide; FY23 revenue &minus; 1) &times; 100</p>
        <p className="mt-1 text-sm text-granite">Both inputs: RHP v1, p. 182 &middot; &#x20B9; crore</p>
      </div>
    </>
  );
  if (index === 5) return <ReviewList rows={[["Business & financials", "FY24 revenue exceeds FY23; review whether growth is recurring.", "Analyst review"], ["Disclosure & valuation", "Check peer comparability before interpreting any valuation multiples.", "Analyst review"], ["Missing policy evidence", "Group exposure record has not been supplied.", "Open"]]} />;
  if (index === 6) return (
    <>
      <ReviewList rows={checks} />
      <p className="mt-3 rounded-detail bg-canvas p-3 text-sm">Issuer exposure: <strong>64% utilised</strong> &middot; <strong>1.8 pp headroom</strong> against the illustrative cap.</p>
    </>
  );
  if (index === 7) return <ReviewList rows={outputData.map((o) => [o.name, `${o.type} \u00b7 v0.1 \u00b7 Not released`, "Draft"])} />;
  if (index === 8) return <ReviewList rows={[["14:22 \u00b7 Draft pack generated", "System \u00b7 Output v0.1 \u00b7 Policy v2", "Draft"], ["14:08 \u00b7 FY24 revenue verified", "Demo reviewer \u00b7 Source RHP v1, p. 182", "Logged"], ["13:51 \u00b7 Source registered", "Demo analyst \u00b7 RHP v1 retained", "Logged"]]} />;
  if (index === 9) return <ReviewList rows={["Extraction accuracy", "Numerical reconciliation", "Source traceability", "Policy coverage", "Output completeness", "Reviewability"].map((name, i) => [name, ["Compare fields to annotated reference values", "Match calculations against expected results", "Follow each material value back to a page", "Check mapped rules against the policy set", "Check required fields in the review pack", "Check that reviewers can resolve and explain issues"][i], "Not measured"])} />;
  // default: dashboard
  return <ReviewList rows={[[caseName, "4 documents registered \u00b7 3 verified fields \u00b7 Evidence review", "In review"], ["Group exposure check", "1 of 2 policy checks passed \u00b7 Exposure evidence missing", "MANUAL REVIEW"], ["Risk reviewer", "Investigate EX\u201301 before approval or release", "Pending"]]} />;
}

function OutputPreview({ index }: { index: number }) {
  const out = outputData[index];
  return (
    <div className="min-w-0 rounded-control border border-ink-10 bg-paper p-4 sm:p-6">
      <div className="flex items-center justify-between gap-2 border-b border-ink-10 pb-3">
        <p className="flex items-center gap-2 text-sm font-bold"><Icon name={out.icon} className="size-4" />{out.name} &middot; v0.1</p>
        <Badge tone="review">Draft</Badge>
      </div>
      <h3 className="mt-4 text-subhead font-medium tracking-tight">{caseName}</h3>
      <div className="mt-3">
        {index === 0 ? (
          <>
            <table className="w-full text-left text-sm tabular-nums"><thead><tr className="bg-canvas"><th scope="col" className="p-2">Input &middot; &#x20B9; crore</th><th scope="col" className="p-2 text-right">FY23</th><th scope="col" className="p-2 text-right">FY24</th></tr></thead><tbody>{metrics.map((m) => <tr key={m.name} className="border-b border-ink-10"><th scope="row" className="p-2 font-medium">{m.short}</th><td className="p-2 text-right">{m.prior}</td><td className="p-2 text-right">{m.value}</td></tr>)}</tbody></table>
            <p className="mt-3 text-sm text-granite">Source: RHP v1, p. 182 &middot; Restated financial information</p>
          </>
        ) : index === 1 ? (
          <div className="space-y-3">
            <p><strong>Financial summary.</strong> FY24 revenue of &#x20B9;1,248.60 crore and profit after tax of &#x20B9;94.30 crore (RHP v1, p. 182).</p>
            <p><strong>Open policy item.</strong> Group exposure information has not been supplied.</p>
            <p className="rounded-detail bg-canvas p-3"><strong>Recommendation:</strong> Reserved for the Investment Committee.</p>
          </div>
        ) : index === 2 ? (
          <ReviewList rows={[["EX\u201301 \u00b7 Group exposure", "Supporting exposure record missing \u00b7 Assigned to Risk", "Open"]]} />
        ) : (
          <ReviewList rows={[["14:22 \u00b7 Draft pack generated", "System \u00b7 Output v0.1 \u00b7 Policy v2", "Draft"], ["14:08 \u00b7 FY24 revenue verified", "Demo reviewer \u00b7 Source RHP v1, p. 182 \u00b7 No correction", "Logged"], ["13:51 \u00b7 Source registered", "Demo analyst \u00b7 RHP v1 retained", "Logged"]]} />
        )}
      </div>
    </div>
  );
}

/* ━━ Main Landing Page ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ */

export function LandingPage() {
  const navigate = useNavigate();
  const { theme, toggle } = useTheme();
  const { user, leave } = useSession();

  const [runs, setRuns] = useState<RunRow[] | null>(null);
  const [issuer, setIssuer] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [selected, setSelected] = useState(0);
  const [mode, setMode] = useState(0);
  const [stage, setStage] = useState(0);
  const [module, setModule] = useState(0);
  const [output, setOutput] = useState(0);
  const [active, setActive] = useState("platform");
  const [docked, setDocked] = useState(false);
  const [workflowSeen, setWorkflowSeen] = useState(false);

  const workspaceDialog = useRef<HTMLDialogElement>(null);
  const mobileNav = useRef<HTMLDialogElement>(null);
  const workflowRef = useRef<HTMLElement>(null);

  const load = useCallback(() => {
    api.get<RunRow[]>("/api/runs").then(setRuns).catch(() => setRuns([]));
  }, []);

  useEffect(load, [load]);

  useEffect(() => {
    let raf = 0;
    const sync = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        setDocked(window.scrollY > 14);
        const ids = ["platform", "workflow", "capabilities", "governance", "about"];
        let currentSection = ids[0];
        for (const id of ids) if ((document.getElementById(id)?.getBoundingClientRect().top ?? Infinity) <= 160) currentSection = id;
        if (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 4) currentSection = "about";
        setActive(currentSection);
      });
    };
    sync();
    window.addEventListener("scroll", sync, { passive: true });
    window.addEventListener("resize", sync);
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) { setWorkflowSeen(true); observer.disconnect(); }
    }, { threshold: 0.2 });
    if (workflowRef.current) observer.observe(workflowRef.current);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("scroll", sync); window.removeEventListener("resize", sync); observer.disconnect(); };
  }, []);

  async function create() {
    if (!issuer.trim()) return;
    setError(null);
    try {
      const run = await api.post<RunRow>("/api/runs", { issuer: issuer.trim() });
      navigate(`/runs/${run.run_id}/documents`);
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  // Always ask which case, never guess at one. Jumping straight into the
  // first run whenever one happened to exist hid the only door to a second
  // issuer, because the dialog below is where a new appraisal is started.
  // Skipping it made a system built for any IPO look like one wired to Tonbo.
  function openWorkspace() {
    mobileNav.current?.close();
    workspaceDialog.current?.showModal();
  }

  const current = metrics[selected];

  return (
    <div id="top">
      <a href="#platform" className="fixed top-1 left-1 z-50 -translate-y-[160%] rounded-control bg-ink px-4 py-2 text-canvas focus:translate-y-0">Skip to content</a>

      {/* ── Sticky nav ── */}
      <header className={`sticky top-0 z-30 pt-3 pb-2 transition-colors sm:pt-6 ${docked ? "bg-canvas/95 backdrop-blur" : "bg-canvas"}`}>
        <div className={frame}>
          <nav aria-label="Primary navigation" className="flex min-h-16 items-center justify-between gap-3 rounded-full bg-raised px-3 py-1.5 shadow-dock sm:px-5 lg:px-6">
            <Brand />
            <div className="hidden items-center gap-4 lg:flex xl:gap-8">
              {nav.map(([label, id]) => (
                <a key={id} href={`#${id}`} aria-current={active === id ? "location" : undefined}
                  className="relative flex min-h-11 items-center px-1 font-medium tracking-tight transition-colors hover:text-clay">
                  {label}
                  <span className={`absolute right-1 bottom-1 left-1 h-0.5 origin-left rounded-full bg-signal transition-transform ${active === id ? "scale-x-100" : "scale-x-0"}`} />
                </a>
              ))}
            </div>
            <div className="hidden items-center gap-3 lg:flex">
              <button onClick={toggle} title={`Switch to ${theme === "dark" ? "light" : "dark"} mode`} className="grid size-9 place-items-center rounded-full border border-ink-10 text-granite transition hover:bg-wash hover:text-ink">
                <Icon name={theme === "dark" ? "sun" : "moon"} className="size-4" />
              </button>
              <span className="text-xs text-granite">{user.name}</span>
              <Action onClick={openWorkspace} icon="diagonal">Open Workspace</Action>
            </div>
            <button type="button" onClick={() => mobileNav.current?.showModal()} aria-haspopup="dialog" aria-label="Open navigation" className="grid size-11 place-items-center rounded-full border border-ink-15 hover:bg-canvas lg:hidden">
              <Icon name="menu" />
            </button>
          </nav>
        </div>
      </header>

      <main>
        {/* ── Hero + workspace preview ── */}
        <section id="platform" className={`${frame} pt-9 pb-6 sm:pt-12 lg:pt-16`}>
          <div className="grid items-center gap-8 lg:grid-cols-[.84fr_1.16fr] lg:gap-8 xl:gap-12">
            <div className="animate-arrive">
              <Eyebrow>AI-powered IPO appraisal workspace</Eyebrow>
              <h1 className="mt-5 text-[2.5rem] leading-none font-medium tracking-[-0.02em] sm:text-5xl xl:text-hero">
                Every Investment Figure.<br /><span className="text-clay">Accounted For.</span>
              </h1>
              <p className="mt-5 max-w-[26rem] text-lg leading-snug text-granite">
                Transform complex IPO disclosures into evidence-backed investment workings, financial analysis and review-ready IC notes — without surrendering control of the investment decision.
              </p>
              <div className="mt-7 flex flex-wrap gap-2">
                <Action href="#capabilities">Explore the Platform</Action>
                <Action href="#workflow" variant="secondary" icon="play">See How It Works</Action>
              </div>
              <div className="mt-7 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-ink-10 pt-4 text-sm text-granite">
                <span className="font-bold text-ink">AUreka 2026</span>
                <span aria-hidden="true" className="text-taupe">/</span>
                <span>AU Small Finance Bank &middot; Use Case 2</span>
              </div>
            </div>
            <div className="relative isolate min-w-0 animate-arrive overflow-hidden rounded-stadium bg-charcoal p-3 text-canvas [animation-delay:110ms] sm:p-5">
              <svg aria-hidden="true" viewBox="0 0 660 480" preserveAspectRatio="xMidYMid slice" className="pointer-events-none absolute inset-0 -z-10 h-full w-full text-canvas-15">
                <defs><pattern id="registration-grid" width="24" height="24" patternUnits="userSpaceOnUse"><path d="M12 10v4m-2-2h4" stroke="currentColor" strokeWidth=".75" /></pattern></defs>
                <path d="M0 0h660v480H0z" fill="url(#registration-grid)" />
              </svg>
              <div className="flex flex-wrap items-center justify-between gap-2 px-2 pt-1 pb-3 text-sm font-bold">
                <span className="flex items-center gap-2"><span className="size-2 rounded-full bg-orbit" /> Workspace preview</span>
                <span className="text-taupe">01 / Evidence-led appraisal</span>
              </div>
              <CasePreview mode={mode} setMode={setMode} selected={selected} select={setSelected} />
              <div className="flex items-center justify-between gap-2 px-2 pt-2 pb-0.5 text-sm text-taupe">
                <span>Fictional issuer &middot; Demo data</span>
                <button type="button" onClick={openWorkspace} className="inline-flex min-h-11 shrink-0 items-center gap-1.5 font-bold whitespace-nowrap text-canvas hover:underline">
                  Open demo <Icon name="diagonal" className="size-3.5" />
                </button>
              </div>
            </div>
          </div>
          {/* Four pillars */}
          <div className="mt-8 grid grid-cols-2 gap-px overflow-hidden rounded-control border border-ink-10 bg-ink-10 md:mt-10 md:grid-cols-4">
            {([["search", "AI extracts.", "01"], ["calc", "Code calculates.", "02"], ["shield", "Policy checks.", "03"], ["person", "Humans approve.", "04"]] as const).map(([icon, label, num]) => (
              <div key={label} className="flex min-h-16 items-center gap-2 bg-paper px-3 py-3 sm:gap-3 sm:px-5">
                <span className="grid size-8 shrink-0 place-items-center rounded-full bg-canvas text-clay"><Icon name={icon} className="size-4" /></span>
                <span className="text-base leading-tight font-bold">{label}</span>
                <span className="ml-auto hidden text-sm text-granite xl:block">{num}</span>
              </div>
            ))}
          </div>
        </section>

        {/* ── The appraisal challenge ── */}
        <section className={`${frame} ${sectionPad}`}>
          <div className="grid gap-8 md:grid-cols-[.9fr_1.1fr] md:gap-16">
            <div>
              <Eyebrow>The appraisal challenge</Eyebrow>
              <Heading className="mt-4 max-w-sm">IPO appraisal is a document-intensive process.</Heading>
              <p className="mt-4 max-w-sm text-lg text-granite">Finding a number is only the first step. The harder work is proving it belongs in the investment decision.</p>
            </div>
            <ol className="border-t border-ink-15">
              {problems.map(([title, body], i) => (
                <li key={title} className="grid grid-cols-[2rem_1fr] gap-3 border-b border-ink-15 py-4">
                  <span className="text-sm font-bold text-clay">0{i + 1}</span>
                  <div><h3 className="text-xl leading-tight font-bold tracking-tight">{title}</h3><p className="mt-1 text-granite">{body}</p></div>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* ── Workflow pipeline ── */}
        <section id="workflow" ref={workflowRef} className="bg-paper">
          <div className={`${frame} ${sectionPad}`}>
            <Intro label="The Prospect approach" title="A verification pipeline, not a document chatbot.">Follow an IPO case from raw disclosure to a draft review pack. Select any step to see what happens there.</Intro>
            <div role="tablist" aria-label="Verification pipeline stages" className="relative isolate mt-8 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-8">
              <span aria-hidden="true" className={`absolute top-9 right-[6%] left-[6%] -z-10 hidden h-px bg-orbit lg:block ${workflowSeen ? "origin-left animate-progress" : ""}`} />
              {stages.map((s, i) => (
                <button id={`stage-${i}`} key={s.name} type="button" role="tab" aria-selected={stage === i} aria-controls="stage-detail" tabIndex={stage === i ? 0 : -1}
                  onKeyDown={(e) => tabKeys(e, i, stages.length, setStage, "stage")} onClick={() => setStage(i)}
                  className={`group flex min-h-11 items-center gap-2 rounded-control p-2 text-left transition-colors hover:bg-canvas lg:flex-col lg:text-center ${workflowSeen ? "animate-arrive" : ""} ${stage === i ? "bg-canvas" : ""}`}
                  style={{ animationDelay: `${i * 42}ms` }}>
                  <span className={`grid size-12 shrink-0 place-items-center rounded-full border transition-colors lg:size-14 ${stage === i ? "border-ink bg-ink text-canvas" : "border-ink-15 bg-paper text-clay"}`}>
                    <Icon name={s.icon} />
                  </span>
                  <span>
                    <span className="block text-sm font-bold">{s.name}</span>
                    <span className="hidden text-sm leading-tight text-granite sm:block">{s.verb}</span>
                  </span>
                </button>
              ))}
            </div>
            <div id="stage-detail" role="tabpanel" aria-labelledby={`stage-${stage}`} tabIndex={0} className="mt-4 flex min-h-28 items-center rounded-control border border-ink-10 bg-canvas p-4 sm:px-6">
              <div key={stage} className="animate-swap">
                <p className="text-sm font-bold text-clay">Stage {String(stage + 1).padStart(2, "0")} / 08</p>
                <p className="mt-1 text-lg font-bold">{stages[stage].name}</p>
                <p className="text-granite">{stages[stage].detail}</p>
              </div>
            </div>
          </div>
        </section>

        {/* ── Capabilities ── */}
        <section id="capabilities" className={`${frame} ${sectionPad}`}>
          <Intro label="Platform capabilities" title="One workspace. Every stage of IPO appraisal.">Explore the modules analysts and reviewers use to move a case from intake through release.</Intro>
          <div className="mt-8 grid min-w-0 overflow-hidden rounded-stadium border border-ink-10 bg-paper md:grid-cols-[15rem_minmax(0,1fr)] lg:grid-cols-[17rem_minmax(0,1fr)]">
            <div role="tablist" aria-label="Platform modules" className="grid grid-cols-2 content-start gap-0.5 border-b border-ink-10 bg-wash/45 p-3 sm:p-4 md:grid-cols-1 md:border-r md:border-b-0">
              {modules.map((m, i) => (
                <button id={`module-${i}`} key={m.name} type="button" role="tab" aria-selected={module === i} aria-controls="module-detail" tabIndex={module === i ? 0 : -1}
                  onKeyDown={(e) => tabKeys(e, i, modules.length, setModule, "module")} onClick={() => setModule(i)}
                  className={`flex min-h-11 min-w-0 items-center gap-1.5 rounded-control px-2 py-1 text-left text-sm leading-tight font-bold transition-colors sm:px-3 ${module === i ? "bg-ink text-canvas" : "text-ink hover:bg-paper"}`}>
                  <Icon name={m.icon} className="size-4" />{m.name}
                </button>
              ))}
            </div>
            <div id="module-detail" role="tabpanel" aria-labelledby={`module-${module}`} tabIndex={0} className="min-w-0 p-4 sm:p-6 md:min-h-[34rem] lg:p-8">
              <div key={module} className="animate-swap">
                <p className="text-sm font-bold text-clay">{String(module + 1).padStart(2, "0")} / {modules[module].name}</p>
                <h3 className="mt-2 text-subhead font-medium tracking-[-0.02em]">{modules[module].title}</h3>
                <p className="mt-2 max-w-xl text-granite">{modules[module].description}</p>
                <div className="mt-3 flex flex-wrap gap-2">{modules[module].tags.map((tag) => <Badge key={tag}>{tag}</Badge>)}</div>
                <div className="mt-5 min-w-0 rounded-control border border-ink-10 bg-raised p-3 sm:p-4">
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2 border-b border-ink-10 pb-2">
                    <p className="text-sm font-bold">IPO–026 &middot; Meridian Renewables</p>
                    <Badge>Demo data</Badge>
                  </div>
                  <ModuleVisual index={module} selected={selected} select={setSelected} />
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ── Three layers ── */}
        <section className="bg-paper">
          <div className={`${frame} ${sectionPad}`}>
            <Intro label="How it works" title="Three layers. Three responsibilities.">Each layer has a defined job. None can take over the investment decision.</Intro>
            <div className="mt-8 grid gap-3 md:grid-cols-3">
              {layers.map(([n, name, verb, body, icon], i) => (
                <article key={name} className={`relative rounded-stadium border border-ink-10 p-6 lg:p-8 ${i === 2 ? "bg-ink text-canvas" : i === 1 ? "bg-wash" : "bg-canvas"}`}>
                  <div className="flex items-center justify-between">
                    <span className={`grid size-12 place-items-center rounded-full ${i === 2 ? "bg-canvas text-ink" : "bg-paper text-clay"}`}><Icon name={icon} /></span>
                    <span className={i === 2 ? "text-taupe" : "text-clay"}>{n}</span>
                  </div>
                  <p className="mt-6 text-sm font-bold">{name}</p>
                  <h3 className="mt-1 text-subhead font-medium tracking-[-0.02em]">{verb}</h3>
                  <p className={`mt-3 ${i === 2 ? "text-canvas" : "text-granite"}`}>{body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* ── Evidence & trust ── */}
        <section id="evidence" className={`${frame} ${sectionPad}`}>
          <Intro label="Evidence & trust" title="A number must prove where it came from.">Select a financial field to see its value, reporting period and matching line in the original disclosure.</Intro>
          <div className="mt-8 rounded-stadium bg-charcoal p-4 text-canvas sm:p-6 lg:p-8">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <p className="flex items-center gap-2 font-bold"><Icon name="search" /> Evidence inspection</p>
              <Badge>Illustrative case &middot; IPO–026</Badge>
            </div>
            <div className="grid gap-3 md:grid-cols-[.85fr_1.15fr]">
              <div className="min-w-0 rounded-control bg-paper p-4 text-ink sm:p-6">
                <div role="group" aria-label="Financial fields" className="flex flex-wrap gap-1.5">
                  {metrics.map((m, i) => <button type="button" key={m.name} aria-pressed={i === selected} onClick={() => setSelected(i)} className={`min-h-11 rounded-full px-3 text-sm font-bold transition-colors ${i === selected ? "bg-ink text-canvas" : "bg-canvas hover:bg-wash"}`}>{m.short}</button>)}
                </div>
                <div key={selected} className="mt-4 animate-swap" aria-live="polite">
                  <p className="text-sm text-granite">{current.name}</p>
                  <p className="mt-1 text-section leading-none font-medium tracking-tight tabular-nums">&#x20B9;{current.value}<span className="ml-2 text-base text-granite">crore</span></p>
                  <dl className="mt-4 grid grid-cols-2 gap-3 border-t border-ink-10 pt-3 text-sm">
                    <div><dt className="text-granite">Reporting period</dt><dd className="font-bold">FY ended 31 Mar 2024</dd></div>
                    <div><dt className="text-granite">Unit</dt><dd className="font-bold">INR crore</dd></div>
                  </dl>
                  <div className="mt-3"><Badge tone="verified">Verified against source</Badge></div>
                </div>
                <details className="mt-2 border-t border-ink-10">
                  <summary className="min-h-11 py-3 text-sm font-bold text-clay">Verification details</summary>
                  <p className="pb-2 text-sm text-granite">RHP v1, p. 182. The value, unit and period match the restated financial table. Any correction is recorded separately from the original source.</p>
                </details>
              </div>
              <div className="text-ink"><SourcePage selected={selected} /></div>
            </div>
          </div>
          <ul className="mt-4 grid gap-x-6 md:grid-cols-2">
            {["No number without supporting evidence.", "No financial arithmetic inside the language model.", "No silent choice between conflicting sources.", "No automated conclusion when policy information is uncertain."].map((rule) => (
              <li key={rule} className="flex items-start gap-2 border-b border-ink-10 py-3 font-medium"><Icon name="check" className="mt-0.5 size-4 text-clay" />{rule}</li>
            ))}
          </ul>
        </section>

        {/* ── Outputs ── */}
        <section id="outputs" className="bg-paper">
          <div className={`${frame} ${sectionPad}`}>
            <Intro label="Review-ready outputs" title="From scattered disclosures to structured investment working.">Four deliverables, one evidence base. Drafts stay drafts until reviewers approve them for release.</Intro>
            <div className="mt-8 grid gap-3 md:grid-cols-[.85fr_1.15fr]">
              <div role="tablist" aria-label="Output document previews" className="grid content-start gap-2">
                {outputData.map((o, i) => (
                  <button id={`output-${i}`} key={o.name} type="button" role="tab" aria-selected={output === i} aria-controls="output-detail" tabIndex={output === i ? 0 : -1}
                    onKeyDown={(e) => tabKeys(e, i, outputData.length, setOutput, "output")} onClick={() => setOutput(i)}
                    className={`flex min-h-11 items-center gap-3 rounded-control border p-3 text-left transition-colors ${output === i ? "border-ink bg-ink text-canvas" : "border-ink-10 bg-canvas hover:bg-wash"}`}>
                    <span className={`grid size-9 shrink-0 place-items-center rounded-full ${output === i ? "bg-canvas text-ink" : "bg-paper text-clay"}`}><Icon name={o.icon} className="size-4" /></span>
                    <span className="flex-1">
                      <span className="block font-bold">{o.name} <span className={`text-sm font-medium ${output === i ? "text-taupe" : "text-granite"}`}>&middot; {o.type}</span></span>
                      <span className={`block text-sm ${output === i ? "text-canvas" : "text-granite"}`}>{o.description}</span>
                    </span>
                    <Icon name="arrow" className="size-4" />
                  </button>
                ))}
              </div>
              <div role="tabpanel" tabIndex={0} id="output-detail" aria-labelledby={`output-${output}`} className="min-w-0 rounded-stadium bg-wash p-3 sm:p-5">
                <div key={output} className="animate-swap"><OutputPreview index={output} /></div>
              </div>
            </div>
            <p className="mt-4 flex items-center gap-2 font-bold"><Icon name="person" className="size-4 text-clay" /> The recommendation field remains with the Investment Committee.</p>
          </div>
        </section>

        {/* ── Governance ── */}
        <section id="governance" className={`${frame} ${sectionPad}`}>
          <div className="grid gap-8 md:grid-cols-[.9fr_1.1fr] md:gap-16">
            <div>
              <Eyebrow>Governance & control</Eyebrow>
              <Heading className="mt-4 max-w-sm">Built for accountability. Designed for review.</Heading>
              <p className="mt-4 max-w-sm text-lg text-granite">PROSPECT supports institutional appraisal. It does not issue buy or sell recommendations, execute trades or make autonomous investment decisions.</p>
            </div>
            <div className="grid gap-x-5 sm:grid-cols-2">
              {governance.map(([name, body]) => (
                <article key={name} className="border-t border-ink-15 py-3">
                  <h3 className="flex items-center gap-2 font-bold"><Icon name="shield" className="size-4 text-clay" />{name}</h3>
                  <p className="mt-1 text-granite">{body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>
      </main>

      {/* ── Footer ── */}
      <footer id="about" className="bg-ink text-canvas">
        <div className={`${frame} pt-14 pb-10 md:pt-20 md:pb-14`}>
          <div className="grid gap-4 border-b border-canvas-25 pb-10 md:grid-cols-[1.15fr_.85fr] md:items-end">
            <div>
              <Eyebrow>IPO intelligence, under your control</Eyebrow>
              <Heading className="mt-4">Make every figure explainable.</Heading>
              <p className="mt-3 max-w-md text-lg text-taupe">Move from manual document verification to a structured, evidence-driven IPO appraisal workflow.</p>
            </div>
            <div className="flex flex-wrap gap-2 md:justify-end">
              <Action href="#capabilities" variant="light">Explore PROSPECT</Action>
              <Action href="#workflow" variant="darkOutline">View the Workflow</Action>
            </div>
          </div>
          <div className="grid gap-6 border-b border-canvas-25 py-8 sm:grid-cols-2 lg:grid-cols-[1.25fr_.75fr_.85fr_1fr]">
            <div>
              <Brand light />
              <p className="mt-2 max-w-60 text-sm text-taupe">AI-powered IPO appraisal and investment working automation for institutional teams.</p>
            </div>
            <FooterLinks title="Platform" links={nav.slice(0, 3)} />
            <FooterLinks title="Review & control" links={[["Evidence", "evidence"], ["Outputs", "outputs"], ["Governance", "governance"]]} />
            <div>
              <p className="text-sm font-bold tracking-wide text-taupe uppercase">Product concept</p>
              <p className="mt-3 font-bold">AUreka 2026</p>
              <p className="text-sm text-taupe">AU Small Finance Bank &middot; Use Case 2</p>
              <button type="button" onClick={openWorkspace} className="inline-flex min-h-11 items-center gap-2 text-sm font-bold hover:underline">
                Open Workspace <Icon name="diagonal" className="size-3.5" />
              </button>
            </div>
          </div>
          <div className="mt-5 flex flex-wrap justify-between gap-2 text-sm text-taupe">
            <p>PROSPECT &middot; AUreka 2026</p>
            <p>Illustrative concept and demo data. Not investment advice or a live investing service.</p>
          </div>
        </div>
      </footer>

      {/* ── Workspace dialog (create/pick run) ── */}
      <dialog ref={workspaceDialog} className="m-auto max-h-[90dvh] w-[calc(100%-2rem)] max-w-2xl overflow-auto rounded-stadium border border-ink-10 bg-canvas p-4 text-ink shadow-paper backdrop:bg-ink-60 sm:p-6">
        <div className="mb-4 flex items-start justify-between gap-2">
          <div>
            <Eyebrow>Open workspace</Eyebrow>
            <h2 className="mt-2 text-subhead font-medium tracking-tight">Start or continue an appraisal</h2>
          </div>
          <button autoFocus type="button" aria-label="Close" onClick={() => workspaceDialog.current?.close()} className="grid size-11 shrink-0 place-items-center rounded-full border border-ink-15 hover:bg-wash">
            <Icon name="close" />
          </button>
        </div>
        <div className="mt-2">
          <h3 className="text-sm font-bold uppercase tracking-wide text-granite">New appraisal</h3>
          <div className="mt-2 flex gap-2">
            <input value={issuer} onChange={(e) => setIssuer(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} placeholder="Issuer name" className="input-field flex-1" />
            <Action onClick={create} icon="arrow">Start a run</Action>
          </div>
          {error && <div className="mt-3"><ErrorNote error={error} /></div>}
        </div>
        {runs && runs.length > 0 && (
          <div className="mt-6">
            <h3 className="text-sm font-bold uppercase tracking-wide text-granite">Existing runs</h3>
            <ul className="mt-2 divide-y divide-ink-10 rounded-control border border-ink-10 bg-paper">
              {runs.map((run) => (
                <li key={run.run_id}>
                  <a href={`/runs/${run.run_id}/documents`} className="group flex items-center justify-between px-4 py-3 transition hover:bg-wash">
                    <span>
                      <span className="font-semibold">{run.issuer}</span>
                      <span className="ml-2 font-mono text-xs text-taupe">{run.run_id}</span>
                    </span>
                    <span className="flex items-center gap-3">
                      <span className="text-xs text-granite">{run.verified_fields} verified &middot; {run.open_conflicts} conflicts</span>
                      <Icon name="arrow" className="size-3.5 text-taupe transition group-hover:translate-x-0.5 group-hover:text-ink" />
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          </div>
        )}
        {runs === null && <Spinner />}
      </dialog>

      {/* ── Mobile nav ── */}
      <dialog ref={mobileNav} aria-label="Site navigation" className="m-auto w-[calc(100%-2rem)] max-w-sm rounded-stadium border border-ink-10 bg-paper p-5 text-ink shadow-paper backdrop:bg-ink-60">
        <div className="flex items-center justify-between gap-2">
          <Brand />
          <button autoFocus type="button" aria-label="Close navigation" onClick={() => mobileNav.current?.close()} className="grid size-11 place-items-center rounded-full border border-ink-15 hover:bg-wash">
            <Icon name="close" />
          </button>
        </div>
        <nav aria-label="Mobile navigation" className="mt-4 grid divide-y divide-ink-10">
          {nav.map(([label, id]) => (
            <a key={id} href={`#${id}`} aria-current={active === id ? "location" : undefined} onClick={() => mobileNav.current?.close()}
              className={`flex min-h-11 items-center justify-between py-2 font-bold ${active === id ? "text-clay" : ""}`}>
              {label}<Icon name="arrow" className="size-4" />
            </a>
          ))}
        </nav>
        <div className="mt-4 flex items-center justify-between gap-2">
          <Action onClick={openWorkspace} icon="diagonal">Open Workspace</Action>
          <span className="text-xs text-granite">{user.name}</span>
          <button onClick={leave} className="text-xs text-granite underline">Sign out</button>
        </div>
      </dialog>
    </div>
  );
}
