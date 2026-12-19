/**
 * Screen 3 - conflicts.
 *
 * The system shows both values and selects neither. A reviewer picks one and
 * says why, and until they do the field is absent from every figure
 * downstream. This screen is where that handover happens.
 */

import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { useCanReview } from "../lib/session";
import type { ConflictRow } from "../lib/types";
import {
  Button,
  Card,
  Empty,
  ErrorNote,
  Mono,
  Spinner,
} from "../components/primitives";
import { PageViewer, type Citation } from "../components/PageViewer";

export function Conflicts({
  runId,
  onChange,
}: {
  runId: string;
  onChange: () => void;
}) {
  const [rows, setRows] = useState<ConflictRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [citation, setCitation] = useState<Citation | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api
      .get<ConflictRow[]>(`/api/runs/${runId}/conflicts`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  useEffect(load, [load]);

  async function rescan() {
    setBusy(true);
    try {
      await api.post(`/api/runs/${runId}/conflicts/scan`);
      load();
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const open = (rows ?? []).filter((r) => !r.resolved);
  const settled = (rows ?? []).filter((r) => r.resolved);

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,480px)]">
      <div className="space-y-4">
        {error && <ErrorNote error={error} />}

        <Card
          title={`Open conflicts${open.length ? ` (${open.length})` : ""}`}
          subtitle="Two sources disagree. The field is withheld from every output until someone chooses."
          right={
            <Button onClick={rescan} disabled={busy}>
              Rescan
            </Button>
          }
        >
          {rows === null ? (
            <Spinner />
          ) : open.length === 0 ? (
            <Empty>
              No source disagreements are open. Values that appear in more than
              one document agree exactly.
            </Empty>
          ) : (
            <ul className="divide-y divide-slate-100">
              {open.map((row) => (
                <Conflict
                  key={row.id}
                  runId={runId}
                  conflict={row}
                  onShow={setCitation}
                  onResolved={() => {
                    load();
                    onChange();
                  }}
                />
              ))}
            </ul>
          )}
        </Card>

        {settled.length > 0 && (
          <Card
            title={`Resolved (${settled.length})`}
            subtitle="Kept on the record. A resolution is never deleted; a further correction supersedes it."
          >
            <ul className="divide-y divide-slate-100 text-xs">
              {settled.map((row) => (
                <li key={row.id} className="px-4 py-2.5">
                  <span className="font-medium text-ink">{row.label}</span>
                  <span className="ml-2 text-slate-500">
                    chose reading #{row.decision_id ?? "—"}
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>

      <Card className="h-fit min-h-[360px] overflow-hidden lg:sticky lg:top-16">
        <PageViewer citation={citation} />
      </Card>
    </div>
  );
}

function Conflict({
  runId,
  conflict,
  onShow,
  onResolved,
}: {
  runId: string;
  conflict: ConflictRow;
  onShow: (citation: Citation) => void;
  onResolved: () => void;
}) {
  // Nothing is chosen in advance: a suggestion is shown, not taken.
  const [chosen, setChosen] = useState<number | null>(null);
  const canReview = useCanReview();
  const [rationale, setRationale] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function resolve() {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/conflicts/${conflict.id}/resolve`, {
        chosen_field_id: chosen,
        rationale: rationale.trim(),
      });
      onResolved();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="px-4 py-4">
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-xs font-semibold text-ink">{conflict.label}</h3>
        {conflict.gap_pct !== null && (
          <span
            className="text-[11px] tabular-nums text-amber-700"
            title="Any difference at all opens a conflict. These are printed figures, not measurements, so there is no tolerance below which a gap is rounding."
          >
            gap {conflict.gap_pct.toPrecision(3)}%
          </span>
        )}
      </div>
      <Mono>{conflict.field_key}</Mono>
      {conflict.reopened > 0 && (
        <p className="mt-1 text-[11px] text-assumed">
          Reopened: a new reading arrived after this was decided, so the earlier
          decision no longer stands.
        </p>
      )}

      <ul className="mt-3 space-y-2">
        {conflict.candidates.map((candidate, index) => (
          <li key={`${candidate.field_id ?? "x"}-${index}`}>
            <label
              className={`flex cursor-pointer items-start gap-3 rounded border px-3 py-2 transition ${
                chosen === candidate.field_id
                  ? "border-ink bg-slate-50"
                  : "border-slate-200 hover:bg-slate-50"
              }`}
            >
              <input
                type="radio"
                name={`conflict-${conflict.id}`}
                checked={chosen === candidate.field_id}
                onChange={() => setChosen(candidate.field_id)}
                className="mt-0.5"
              />
              <span className="flex-1">
                <span className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-ink">
                    {candidate.value}
                    {candidate.unit && (
                      <span className="ml-1 font-normal text-slate-500">
                        {candidate.unit}
                      </span>
                    )}
                  </span>
                  <span className="text-[10px] text-slate-500">
                    rank {candidate.rank}
                    {candidate.field_id === conflict.suggested_field_id &&
                      " · suggested"}
                  </span>
                </span>
                <span className="mt-0.5 block text-[11px] text-slate-600">
                  {candidate.doc_name}
                  {candidate.page !== null && ` · p.${candidate.page}`}
                </span>
                {candidate.quote && (
                  <span className="mt-1 block text-[11px] italic text-slate-500">
                    &ldquo;{candidate.quote.slice(0, 160)}&rdquo;
                  </span>
                )}
              </span>
            </label>
            {candidate.page !== null && (
              <button
                onClick={() =>
                  onShow({
                    documentId: null,
                    documentName: candidate.doc_name,
                    page: candidate.page,
                    quote: candidate.quote,
                  })
                }
                className="mt-1 pl-7 text-[11px] text-slate-500 underline-offset-2 hover:text-ink hover:underline"
              >
                Show this page
              </button>
            )}
          </li>
        ))}
      </ul>

      <p className="mt-3 text-[11px] text-slate-500">
        {conflict.suggested_reason}
      </p>

      <textarea
        value={rationale}
        onChange={(e) => setRationale(e.target.value)}
        rows={2}
        placeholder="Why this value rather than the other. Recorded against your name and sealed into the audit chain."
        className="mt-2 w-full rounded border border-slate-300 px-2 py-1 text-xs"
      />
      {error && (
        <div className="mt-2">
          <ErrorNote error={error} />
        </div>
      )}
      <div className="mt-2 flex justify-end">
        <Button
          variant="primary"
          onClick={resolve}
          disabled={!canReview || busy || chosen === null || rationale.trim().length < 3}
          title={canReview ? undefined : "A reviewer must decide this"}
        >
          Record this decision
        </Button>
      </div>
    </li>
  );
}
