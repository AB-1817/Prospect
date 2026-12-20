/**
 * Screen 7 - the audit trail.
 *
 * Each event carries the hash of the one before it. The verify button
 * recomputes the whole chain and, if a link is broken, names the event it
 * broke at rather than reporting a general failure.
 */

import { useCallback, useEffect, useState } from "react";
import { api, saveFile } from "../lib/api";
import { useCanReview } from "../lib/session";
import type { AuditRow, Chain } from "../lib/types";
import {
  Button,
  Card,
  Empty,
  ErrorNote,
  Mono,
  Spinner,
} from "../components/primitives";

export function Audit({ runId }: { runId: string }) {
  const [rows, setRows] = useState<AuditRow[] | null>(null);
  const [chain, setChain] = useState<Chain | null>(null);
  const [verifiedAt, setVerifiedAt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const canReview = useCanReview();

  const load = useCallback(() => {
    setError(null);
    api
      .get<AuditRow[]>(`/api/runs/${runId}/audit`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
    api
      .get<Chain>(`/api/runs/${runId}/audit/verify`)
      .then((c) => {
        setChain(c);
        setVerifiedAt(new Date().toLocaleTimeString());
      })
      .catch(() => undefined);
  }, [runId]);

  useEffect(load, [load]);

  async function verify() {
    setChecking(true);
    setError(null);
    try {
      setChain(await api.get<Chain>(`/api/runs/${runId}/audit/verify`));
      setVerifiedAt(new Date().toLocaleTimeString());
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setChecking(false);
    }
  }

  function save(path: string, name: string) {
    setError(null);
    saveFile(`/api/runs/${runId}/${path}`, name).catch((cause: Error) =>
      setError(cause.message),
    );
  }

  return (
    <div className="space-y-4">
      {error && <ErrorNote error={error} />}

      <Card
        title="Chain integrity"
        subtitle="Each event's hash is computed over its own fields together with the hash of the event before it. Changing or removing one breaks every link after it."
        right={
          <div className="flex gap-2">
            <Button onClick={verify} disabled={checking}>
              {checking ? "Recomputing…" : "Verify now"}
            </Button>
            <Button onClick={() => save("audit/export", `audit_${runId}.csv`)}>
              Export CSV
            </Button>
            {canReview && (
              <Button
                variant="primary"
                title="Evidence, calculations, sign-offs and a script that checks them without this system"
                onClick={() => save("audit-package", `audit_package_${runId}.zip`)}
              >
                Audit package
              </Button>
            )}
          </div>
        }
      >
        {chain && (
          <div
            className={`px-4 py-3 text-xs ${
              chain.intact ? "text-calculated" : "text-refused"
            }`}
          >
            <p className="font-semibold">
              {chain.intact
                ? `Intact — ${chain.length} events`
                : `Broken at event ${chain.broken_at}`}
              {verifiedAt && (
                <span className="ml-2 font-normal text-slate-500">
                  (checked at {verifiedAt})
                </span>
              )}
            </p>
            <p className="mt-0.5 text-slate-600">{chain.detail}</p>
          </div>
        )}
      </Card>

      <Card
        title="Timeline"
        subtitle="Newest first. System actions and human decisions are separated, because the question an inspector asks is which was which."
      >
        {rows === null ? (
          <Spinner />
        ) : rows.length === 0 ? (
          <Empty>No events have been recorded for this run.</Empty>
        ) : (
          <ol className="divide-y divide-slate-100">
            {rows.map((row) => (
              <li
                key={row.seq}
                className={
                  chain && !chain.intact && chain.broken_at === row.seq
                    ? "bg-red-50"
                    : undefined
                }
              >
                <div className="flex gap-4 px-4 py-3">
                  <div className="w-10 shrink-0 text-right">
                    <span className="font-mono text-[11px] text-slate-400">
                      {row.seq}
                    </span>
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-baseline justify-between gap-2">
                      <span className="text-xs font-medium text-ink">
                        {row.action}
                      </span>
                      <span className="text-[11px] text-slate-500">
                        <span
                          className={
                            row.actor_kind === "human"
                              ? "font-medium text-extracted"
                              : "text-slate-500"
                          }
                        >
                          {row.actor}
                        </span>{" "}
                        &middot; {new Date(row.at).toLocaleString()}
                      </span>
                    </div>
                    {row.subject && (
                      <p className="mt-0.5 text-[11px] text-slate-600">
                        {row.subject}
                      </p>
                    )}
                    {(row.before_value || row.after_value) && (
                      <p className="mt-1 font-mono text-[11px] text-slate-600">
                        {row.before_value ?? "—"} &rarr;{" "}
                        {row.after_value ?? "—"}
                      </p>
                    )}
                    {row.reason && (
                      <p className="mt-1 text-[11px] italic text-slate-600">
                        {row.reason}
                      </p>
                    )}
                    <p className="mt-1 flex flex-wrap gap-2 text-[10px]">
                      <span className="text-slate-400">prev</span>
                      <Mono>{row.prev_hash.slice(0, 10)}</Mono>
                      <span className="text-slate-400">this</span>
                      <Mono>{row.entry_hash.slice(0, 10)}</Mono>
                    </p>
                  </div>
                </div>
              </li>
            ))}
          </ol>
        )}
      </Card>
    </div>
  );
}
