import { useCallback, useEffect, useState } from "react";
import {
  NavLink,
  Navigate,
  Route,
  Routes,
  useParams,
} from "react-router-dom";
import { api } from "./lib/api";
import { SignedIn, useSession } from "./lib/session";
import type { Health, RunRow, RunSummary } from "./lib/types";
import { Button, ErrorNote, Spinner } from "./components/primitives";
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

/**
 * The appraisal is a numbered sequence. `aside` marks a screen that is not a
 * step in it: IPO Research is an optional feature behind a server flag, it
 * produces no figure that any output depends on, and numbering it 10 would
 * imply the appraisal runs through it. It does not.
 */
const SCREENS = [
  { to: "documents", label: "Documents" },
  { to: "extraction", label: "Extraction" },
  { to: "conflicts", label: "Conflicts" },
  { to: "calculations", label: "Calculations" },
  { to: "policy", label: "Policy" },
  { to: "decision", label: "Decision support" },
  { to: "outputs", label: "Outputs" },
  { to: "audit", label: "Audit" },
  { to: "scorecard", label: "Scorecard" },
  { to: "research", label: "IPO Research", aside: true },
];

export default function App() {
  return (
    <SignedIn>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/runs/:runId/*" element={<Workspace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </SignedIn>
  );
}

function Landing() {
  const [runs, setRuns] = useState<RunRow[] | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [issuer, setIssuer] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.get<RunRow[]>("/api/runs").then(setRuns).catch((e) => setError(e.message));
    api.get<Health>("/api/health").then(setHealth).catch(() => undefined);
  }, []);

  useEffect(load, [load]);

  async function create() {
    if (!issuer.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const run = await api.post<RunRow>("/api/runs", { issuer: issuer.trim() });
      window.location.href = `/runs/${run.run_id}/documents`;
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl px-6 py-16">
      <div className="flex items-baseline justify-between">
        <h1 className="text-2xl font-semibold text-ink">Prospect</h1>
        <Person className="text-slate-600" />
      </div>
      <p className="mt-2 max-w-xl text-sm text-slate-600">
        An IPO appraisal is assembled here, not decided here. A model reads
        pages and proposes values; deterministic code verifies and calculates;
        a person decides.
      </p>

      {health && (
        <dl className="mt-6 grid grid-cols-2 gap-x-8 gap-y-2 text-xs text-slate-600 sm:grid-cols-4">
          <div>
            <dt className="text-slate-400">Policy</dt>
            <dd className="font-mono">{health.policy.hash}</dd>
          </div>
          <div>
            <dt className="text-slate-400">Catalogue</dt>
            <dd>{health.catalogue.fields} fields</dd>
          </div>
          <div>
            <dt className="text-slate-400">Model</dt>
            <dd className={health.model.configured ? "" : "text-assumed"}>
              {health.model.configured ? health.model.name : "not configured"}
            </dd>
          </div>
          <div>
            <dt className="text-slate-400">Database</dt>
            <dd>{health.database}</dd>
          </div>
        </dl>
      )}

      <div className="mt-8 flex gap-2">
        <input
          value={issuer}
          onChange={(e) => setIssuer(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && create()}
          placeholder="Issuer name"
          className="flex-1 rounded border border-slate-300 px-3 py-1.5 text-sm"
        />
        <Button variant="primary" onClick={create} disabled={busy || !issuer.trim()}>
          Start a run
        </Button>
      </div>
      {error && (
        <div className="mt-3">
          <ErrorNote error={error} />
        </div>
      )}

      <h2 className="mt-10 text-sm font-semibold text-ink">Runs</h2>
      {runs === null ? (
        <Spinner />
      ) : runs.length === 0 ? (
        <p className="mt-2 text-sm text-slate-500">
          No runs yet. Name an issuer above to begin.
        </p>
      ) : (
        <ul className="mt-2 divide-y divide-slate-150 rounded border border-slate-200 bg-white">
          {runs.map((run) => (
            <li key={run.run_id}>
              <a
                href={`/runs/${run.run_id}/documents`}
                className="flex items-center justify-between px-4 py-3 hover:bg-slate-50"
              >
                <span>
                  <span className="text-sm font-medium text-ink">
                    {run.issuer}
                  </span>
                  <span className="ml-2 font-mono text-[11px] text-slate-400">
                    {run.run_id}
                  </span>
                </span>
                <span className="text-xs text-slate-500">
                  {run.verified_fields} verified &middot; {run.open_conflicts} open
                  conflict{run.open_conflicts === 1 ? "" : "s"}
                </span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Workspace() {
  const { runId = "" } = useParams();
  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    api
      .get<RunSummary>(`/api/runs/${runId}/summary`)
      .then((body) => {
        setSummary(body);
        setError(null);
      })
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  useEffect(refresh, [refresh]);

  return (
    <div className="min-h-screen">
      <Header runId={runId} summary={summary} />
      <nav className="sticky top-0 z-10 border-b border-slate-200 bg-white/95 backdrop-blur">
        <ol className="mx-auto flex max-w-[1500px] gap-1 overflow-x-auto px-6">
          {SCREENS.map((screen, index) => (
            <li
              key={screen.to}
              className={
                screen.aside ? "ml-3 border-l border-slate-200 pl-3" : undefined
              }
            >
              <NavLink
                to={screen.to}
                title={
                  screen.aside
                    ? "An optional feature, not a step in the appraisal"
                    : undefined
                }
                className={({ isActive }) =>
                  `inline-flex items-center gap-2 border-b-2 px-3 py-2.5 text-xs font-medium transition ${
                    isActive
                      ? "border-ink text-ink"
                      : "border-transparent text-slate-500 hover:text-ink"
                  }`
                }
              >
                <span className="font-mono text-[10px] text-slate-400">
                  {screen.aside ? "\u00b7" : index + 1}
                </span>
                {screen.label}
                <Badge screen={screen.to} summary={summary} />
              </NavLink>
            </li>
          ))}
        </ol>
      </nav>

      <main className="mx-auto max-w-[1500px] px-6 py-6">
        {error && <ErrorNote error={error} />}
        {summary && <Origin run={summary.run} />}
        <Routes>
          <Route index element={<Navigate to="documents" replace />} />
          <Route
            path="documents"
            element={<Documents runId={runId} onChange={refresh} />}
          />
          <Route
            path="extraction"
            element={<Extraction runId={runId} onChange={refresh} />}
          />
          <Route
            path="conflicts"
            element={<Conflicts runId={runId} onChange={refresh} />}
          />
          <Route path="calculations" element={<Calculations runId={runId} />} />
          <Route
            path="policy"
            element={<Policy runId={runId} onChange={refresh} />}
          />
          <Route
            path="decision"
            element={<Decision runId={runId} onChange={refresh} />}
          />
          <Route
            path="outputs"
            element={<Outputs runId={runId} onChange={refresh} />}
          />
          <Route path="audit" element={<Audit runId={runId} />} />
          <Route path="scorecard" element={<Scorecard runId={runId} />} />
          <Route path="research" element={<Research runId={runId} />} />
        </Routes>
      </main>
    </div>
  );
}

/** Whose reading is this? Said on every screen, so a demo cannot mislead. */
function Origin({ run }: { run: RunRow }) {
  if (run.data_origin === "none") return null;
  const seeded = run.data_origin !== "model";
  return (
    <p
      className={`mb-4 rounded border px-3 py-2 text-xs ${
        seeded
          ? "border-amber-300 bg-amber-50 text-amber-900"
          : "border-slate-200 bg-white text-slate-600"
      }`}
    >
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

function Person({ className }: { className: string }) {
  const { user, leave } = useSession();
  return (
    <p className={`text-[11px] ${className}`}>
      {user.name}, {user.role}
      <button onClick={leave} className="ml-3 underline underline-offset-2">
        Sign out
      </button>
    </p>
  );
}

function Badge({
  screen,
  summary,
}: {
  screen: string;
  summary: RunSummary | null;
}) {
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
    <span
      className={`rounded px-1 text-[10px] tabular-nums ${
        urgent ? "bg-amber-100 text-amber-800" : "bg-slate-100 text-slate-500"
      }`}
    >
      {value}
    </span>
  );
}

function Header({
  runId,
  summary,
}: {
  runId: string;
  summary: RunSummary | null;
}) {
  return (
    <header className="border-b border-slate-200 bg-ink text-white">
      <div className="mx-auto flex max-w-[1500px] flex-wrap items-center justify-between gap-4 px-6 py-3">
        <div>
          <a href="/" className="text-xs text-slate-300 hover:text-white">
            Prospect
          </a>
          <h1 className="text-base font-semibold">
            {summary?.issuer || runId}
          </h1>
          <p className="mt-0.5 text-[11px] text-slate-400">
            <span className="font-mono">{runId}</span>
            {summary && (
              <>
                {" "}
                &middot; policy {summary.policy_version}{" "}
                <span className="font-mono">{summary.policy_hash}</span>{" "}
                &middot; model {summary.model_name || "not recorded"}
              </>
            )}
          </p>
        </div>

        <div className="flex items-center gap-4">
          {summary && (
            <p
              title={summary.chain.detail}
              className={`text-[11px] ${
                summary.chain.intact ? "text-emerald-300" : "text-red-300"
              }`}
            >
              {summary.chain.intact
                ? `audit chain intact (${summary.chain.length})`
                : `audit chain broken at event ${summary.chain.broken_at}`}
            </p>
          )}
          <Person className="text-slate-300" />
        </div>
      </div>
    </header>
  );
}
