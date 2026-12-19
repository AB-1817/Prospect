/**
 * Screen 6 - outputs.
 *
 * Generating is the one action that puts figures in front of a person as
 * finished work, so the reconciliation result is shown here as prominently as
 * the download links. A workbook that failed to reconcile is not released, and
 * this screen says so in the server's own words.
 */

import { useCallback, useEffect, useState } from "react";
import { api, downloadUrl, getIdentity } from "../lib/api";
import type { OutputRow, ReleaseResult, RunSummary } from "../lib/types";
import {
  Button,
  Card,
  Empty,
  ErrorNote,
  Mono,
  Spinner,
  Stat,
} from "../components/primitives";

const KIND_LABEL: Record<string, string> = {
  working: "IPO Working (.xlsx)",
  ic_note: "IC Note (.docx)",
  exceptions: "Exception Report (.xlsx)",
  audit: "Audit Trail (.csv)",
};

export function Outputs({
  runId,
  onChange,
}: {
  runId: string;
  onChange: () => void;
}) {
  const [rows, setRows] = useState<OutputRow[] | null>(null);
  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [result, setResult] = useState<ReleaseResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api
      .get<OutputRow[]>(`/api/runs/${runId}/outputs`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
    api
      .get<RunSummary>(`/api/runs/${runId}/summary`)
      .then(setSummary)
      .catch(() => undefined);
  }, [runId]);

  useEffect(load, [load]);

  async function generate() {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const body = await api.post<ReleaseResult>(
        `/api/runs/${runId}/outputs`,
        {},
      );
      setResult(body);
      load();
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
      load();
    } finally {
      setBusy(false);
    }
  }

  function download(id: number) {
    const identity = getIdentity();
    fetch(downloadUrl(id), {
      headers: {
        "X-Prospect-Role": identity.role,
        "X-Prospect-User": identity.name,
      },
    })
      .then(async (response) => {
        if (!response.ok) {
          const detail = await response.json().catch(() => ({}));
          throw new Error(
            (detail as { detail?: string }).detail ?? "download refused",
          );
        }
        const name =
          response.headers
            .get("content-disposition")
            ?.match(/filename="?([^"]+)"?/)?.[1] ?? "output";
        return response.blob().then((blob) => ({ blob, name }));
      })
      .then(({ blob, name }) => {
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = name;
        anchor.click();
        URL.revokeObjectURL(url);
      })
      .catch((cause: Error) => setError(cause.message));
  }

  const latest = new Map<string, OutputRow>();
  (rows ?? []).forEach((row) => {
    const current = latest.get(row.kind);
    if (!current || row.version > current.version) latest.set(row.kind, row);
  });

  return (
    <div className="space-y-4">
      {error && <ErrorNote error={error} />}

      {summary && summary.blocking_exceptions > 0 && (
        <div className="rounded border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-900">
          <strong>{summary.blocking_exceptions}</strong> high-severity
          exception{summary.blocking_exceptions === 1 ? " is" : "s are"} open.
          Outputs can still be generated &mdash; and they will name every one of
          them &mdash; but the note should not be circulated as final until each
          is closed.
        </div>
      )}

      <Card
        title="Generate a version"
        subtitle="The workbook is built first and its formulas are re-derived in Python. Nothing else is written unless they match exactly."
        right={
          <Button variant="primary" onClick={generate} disabled={busy}>
            {busy ? "Building…" : "Generate outputs"}
          </Button>
        }
      >
        {summary && (
          <dl className="grid grid-cols-2 divide-x divide-slate-150 border-b border-slate-150 sm:grid-cols-4">
            <Stat label="Verified inputs" value={summary.facts} />
            <Stat
              label="Metrics computed"
              value={summary.metrics_computed}
              tone="good"
            />
            <Stat
              label="Metrics refused"
              value={summary.metrics_blocked}
              tone={summary.metrics_blocked ? "warn" : "default"}
            />
            <Stat
              label="Fields withheld"
              value={Object.keys(summary.withheld).length}
              tone={Object.keys(summary.withheld).length ? "warn" : "default"}
              hint="Withheld because sources disagree and nobody has chosen."
            />
          </dl>
        )}

        {result?.reconcile && (
          <div
            className={`px-4 py-3 text-xs ${
              result.ok ? "text-calculated" : "text-refused"
            }`}
          >
            <p className="font-semibold">
              Reconciliation: {result.reconcile.status}
            </p>
            <p className="mt-0.5 text-slate-600">{result.reconcile.summary}</p>
          </div>
        )}
      </Card>

      <Card
        title="Released versions"
        subtitle="Regenerating creates a new version. The earlier one stays on disk, because an audit that cannot see the previous draft cannot tell what changed."
      >
        {rows === null ? (
          <Spinner />
        ) : rows.length === 0 ? (
          <Empty>Nothing has been generated for this run yet.</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-150 text-[11px] uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">Document</th>
                  <th className="px-4 py-2 font-medium text-right">Version</th>
                  <th className="px-4 py-2 font-medium">Reconciliation</th>
                  <th className="px-4 py-2 font-medium">Policy</th>
                  <th className="px-4 py-2 font-medium">Checksum</th>
                  <th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {rows.map((row) => (
                  <tr
                    key={row.id}
                    className={
                      latest.get(row.kind)?.id === row.id
                        ? "bg-white"
                        : "bg-slate-50/50 text-slate-500"
                    }
                  >
                    <td className="px-4 py-2 font-medium text-ink">
                      {KIND_LABEL[row.kind] ?? row.kind}
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums">
                      {row.version}
                    </td>
                    <td className="px-4 py-2">
                      {row.kind !== "working" ? (
                        <span className="text-slate-400">&mdash;</span>
                      ) : row.reconciled ? (
                        <span className="text-calculated">
                          {row.reconcile_report
                            ? `${row.reconcile_report.matched}/${row.reconcile_report.checked} formulas matched`
                            : "reconciled"}
                        </span>
                      ) : (
                        <span className="text-refused">
                          {row.reconcile_report?.summary ?? "not reconciled"}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-2">
                      <Mono>{row.policy_hash ?? "—"}</Mono>
                    </td>
                    <td className="px-4 py-2">
                      <Mono>{row.checksum_sha256.slice(0, 12)}</Mono>
                    </td>
                    <td className="px-4 py-2 text-right">
                      <Button variant="quiet" onClick={() => download(row.id)}>
                        Download
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <p className="border-t border-slate-150 px-4 py-2 text-[11px] text-slate-500">
          A file whose bytes no longer match the checksum recorded at release is
          not served. It has been changed outside the system.
        </p>
      </Card>

      <Card title="What the note will not contain">
        <ul className="space-y-1.5 px-4 py-3 text-[11px] text-slate-600">
          <li>
            A recommendation. The section is present, labelled, and empty. The
            committee writes it.
          </li>
          <li>
            A figure without a page. Every material number carries a reference
            into the source register at the back.
          </li>
          <li>
            An estimate in place of a gap. Where a field could not be verified,
            the line says so and names it as critical or not.
          </li>
        </ul>
      </Card>
    </div>
  );
}
