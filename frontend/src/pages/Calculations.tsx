/**
 * Screen 4 - calculations and lineage.
 *
 * Clicking a metric walks it back: formula, then each input, then the
 * document, page and sentence that input rests on. This is the chain that
 * replaces a second read-through of the prospectus.
 */

import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import type { Lineage, MetricRow } from "../lib/types";
import {
  Card,
  ErrorNote,
  Mono,
  ProvenanceLabel,
  Spinner,
} from "../components/primitives";
import { PageViewer, type Citation } from "../components/PageViewer";
import { TrendBar } from "../components/TrendBar";

export function Calculations({ runId }: { runId: string }) {
  const [rows, setRows] = useState<MetricRow[] | null>(null);
  const [lineage, setLineage] = useState<Lineage | null>(null);
  const [citation, setCitation] = useState<Citation | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .get<MetricRow[]>(`/api/runs/${runId}/metrics`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  useEffect(load, [load]);

  function open(key: string) {
    setCitation(null);
    api
      .get<Lineage>(`/api/runs/${runId}/lineage/${key}`)
      .then(setLineage)
      .catch((cause) => setError((cause as Error).message));
  }

  const computed = (rows ?? []).filter((r) => r.status === "computed");
  const blocked = (rows ?? []).filter((r) => r.status === "blocked");

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,480px)]">
      <div className="space-y-4">
        {error && <ErrorNote error={error} />}

        <TrendBar runId={runId} />

        <Card
          title={`Computed (${computed.length})`}
          subtitle="Exact decimal arithmetic on unrounded inputs. Rounding happens for display only."
        >
          {rows === null ? (
            <Spinner />
          ) : (
            <ul className="divide-y divide-ink-10">
              {computed.map((metric) => (
                <li key={metric.key}>
                  <button
                    onClick={() => open(metric.key)}
                    className={`block w-full px-4 py-2.5 text-left transition ${
                      lineage?.key === metric.key
                        ? "bg-wash"
                        : "hover:bg-wash"
                    }`}
                  >
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="text-xs font-medium text-ink">
                        {metric.label}
                      </span>
                      <span className="font-mono text-xs font-semibold tabular-nums text-calculated">
                        {metric.display}
                      </span>
                    </div>
                    <p className="mt-0.5 font-mono text-[10px] text-granite">
                      {metric.formula}
                    </p>
                    {metric.note && (
                      <p className="mt-0.5 text-[11px] text-granite">
                        {metric.note}
                      </p>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        {blocked.length > 0 && (
          <Card
            title={`Refused (${blocked.length})`}
            subtitle="A guard would not produce a figure. Each says what was missing rather than estimating."
          >
            <ul className="divide-y divide-ink-10">
              {blocked.map((metric) => (
                <li key={metric.key} className="px-4 py-2.5">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="text-xs font-medium text-granite">
                      {metric.label}
                    </span>
                    <span className="text-[11px] font-semibold text-refused">
                      blocked
                    </span>
                  </div>
                  <p className="mt-0.5 text-[11px] text-granite">
                    {metric.blocked_reason}
                  </p>
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>

      <div className="space-y-4 lg:sticky lg:top-16 lg:h-fit">
        {lineage ? (
          <Card
            title={lineage.label}
            subtitle="Every input, back to the page it was read from"
          >
            <div className="border-b border-ink-10 px-4 py-3">
              <div className="flex items-baseline justify-between">
                <ProvenanceLabel kind="calculated" />
                <span className="font-mono text-base font-semibold tabular-nums text-calculated">
                  {lineage.display}
                </span>
              </div>
              <p className="mt-1 font-mono text-[11px] text-granite">
                {lineage.formula}
              </p>
              {lineage.value && (
                <p className="mt-1 text-[11px] text-granite">
                  unrounded <Mono>{lineage.value}</Mono>
                </p>
              )}
            </div>

            <ol className="divide-y divide-ink-10">
              {lineage.inputs.map((node) => (
                <li key={node.key} className="px-4 py-2.5">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="font-mono text-[11px] text-granite">
                      {node.key}
                    </span>
                    <span className="font-mono text-xs font-semibold tabular-nums text-ink">
                      {node.value}
                      <span className="ml-1 font-normal text-granite">
                        {node.unit}
                      </span>
                    </span>
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    <ProvenanceLabel
                      kind={node.origin === "reviewer" ? "assumed" : node.origin === "derived" ? "calculated" : "extracted"}
                    />
                    <span className="text-[11px] text-granite">
                      {node.origin === "reviewer"
                        ? `decided by ${node.reviewer}`
                        : node.origin === "derived"
                          ? "worked out from the other verified figures"
                          : `${node.document}${node.page !== null ? ` p.${node.page}` : ""}`}
                    </span>
                  </div>
                  {node.cell && (
                    <p className="mt-1 text-[11px] text-calculated">
                      {node.cell.reason}
                    </p>
                  )}
                  {node.quote && (
                    <p className="mt-1 text-[11px] italic text-granite">
                      &ldquo;{node.quote.slice(0, 180)}&rdquo;
                    </p>
                  )}
                  {node.rationale && (
                    <p className="mt-1 text-[11px] text-granite">
                      {node.rationale}
                    </p>
                  )}
                  {node.page !== null && (
                    <button
                      onClick={() =>
                        setCitation({
                          documentId: node.document_id,
                          documentName: node.document,
                          page: node.page,
                          quote: node.quote,
                          bbox: node.bbox,
                        })
                      }
                      className="mt-1 text-[11px] text-granite underline-offset-2 hover:text-ink hover:underline"
                    >
                      Show the page
                    </button>
                  )}
                </li>
              ))}
            </ol>
            <dl className="space-y-1 border-t border-ink-10 px-4 py-3 text-[11px] text-granite">
              <div>
                Evidence version <Mono>{lineage.evidence_hash.slice(0, 12)}</Mono>
                {lineage.decision_date && `, as known on ${lineage.decision_date}`}
              </div>
              <div>
                Policy {lineage.policy.version} <Mono>{lineage.policy.hash}</Mono>
                {lineage.policy.checks.length > 0 &&
                  `, used by: ${lineage.policy.checks.map((c) => `${c.name} (${c.status})`).join("; ")}`}
              </div>
              <div>
                {lineage.releases.length === 0
                  ? "No release uses this evidence version yet."
                  : `Released in: ${lineage.releases
                      .map((r) => `${r.status} v${r.version}`)
                      .join(", ")}`}
              </div>
            </dl>
          </Card>
        ) : (
          <Card>
            <p className="px-4 py-8 text-center text-sm text-granite">
              Select a metric to walk it back to its sources.
            </p>
          </Card>
        )}

        {citation && (
          <Card className="min-h-[320px] overflow-hidden">
            <PageViewer citation={citation} />
          </Card>
        )}
      </div>
    </div>
  );
}
