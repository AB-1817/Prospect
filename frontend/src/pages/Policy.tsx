/**
 * Screen 5 - investment policy compliance.
 *
 * Four outcomes, not two. A conditional is not a pass, and a manual review is
 * not a failure: each is a different thing for a person to do.
 */

import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import { useCanReview } from "../lib/session";
import type { CheckRow, ExceptionRow } from "../lib/types";
import {
  Button,
  Card,
  CheckBadge,
  Empty,
  ErrorNote,
  Mono,
  Spinner,
} from "../components/primitives";

export function Policy({
  runId,
  onChange,
}: {
  runId: string;
  onChange: () => void;
}) {
  const [rows, setRows] = useState<CheckRow[] | null>(null);
  const [exceptions, setExceptions] = useState<ExceptionRow[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api
      .get<CheckRow[]>(`/api/runs/${runId}/checks`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
    api
      .get<ExceptionRow[]>(`/api/runs/${runId}/exceptions`)
      .then(setExceptions)
      .catch(() => undefined);
  }, [runId]);

  useEffect(load, [load]);

  async function snapshot() {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/checks/snapshot`);
      load();
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const bySeverity = {
    high: exceptions.filter((e) => e.severity === "high"),
    medium: exceptions.filter((e) => e.severity === "medium"),
    low: exceptions.filter((e) => e.severity === "low"),
  };

  return (
    <div className="space-y-4">
      {error && <ErrorNote error={error} />}

      <Card
        title="Investment policy checks"
        subtitle={
          rows?.length
            ? `Evaluated against policy ${rows[0].policy_version}, file hash ${rows[0].policy_hash}. If the policy file changes, these results are invalid and must be run again.`
            : undefined
        }
        right={
          <Button onClick={snapshot} disabled={busy}>
            Freeze for sign-off
          </Button>
        }
      >
        {rows === null ? (
          <Spinner />
        ) : (
          <ul className="divide-y divide-slate-100">
            {rows.map((check) => (
              <Check
                key={check.rule_id}
                runId={runId}
                check={check}
                onSaved={load}
              />
            ))}
          </ul>
        )}
      </Card>

      <Card
        title={`Exceptions (${exceptions.length})`}
        subtitle="What the appraisal could not establish. The note and the working are only trustworthy because this list exists."
      >
        {exceptions.length === 0 ? (
          <Empty>Nothing is outstanding in this run.</Empty>
        ) : (
          <div className="divide-y divide-slate-100">
            {(["high", "medium", "low"] as const).map((severity) =>
              bySeverity[severity].length === 0 ? null : (
                <div key={severity}>
                  <p
                    className={`px-4 py-1.5 text-[11px] font-semibold uppercase tracking-wide ${
                      severity === "high"
                        ? "bg-red-50 text-red-800"
                        : severity === "medium"
                          ? "bg-amber-50 text-amber-800"
                          : "bg-slate-100 text-slate-600"
                    }`}
                  >
                    {severity} &middot; {bySeverity[severity].length}
                  </p>
                  <ul className="divide-y divide-slate-100">
                    {bySeverity[severity].map((row, index) => (
                      <li key={`${row.subject}-${index}`} className="px-4 py-2.5">
                        <div className="flex items-baseline justify-between gap-3">
                          <span className="text-xs font-medium text-ink">
                            {row.subject}
                          </span>
                          <Mono>{row.category.replace(/_/g, " ")}</Mono>
                        </div>
                        <p className="mt-1 text-[11px] text-slate-600">
                          {row.detail}
                        </p>
                        <p className="mt-1 text-[11px] text-slate-500">
                          <span className="font-medium">To do: </span>
                          {row.action}
                        </p>
                        {row.signed_off_by ? (
                          <p className="mt-1 text-[11px] text-calculated">
                            Accepted by {row.signed_off_by}
                          </p>
                        ) : (
                          row.severity === "high" &&
                          !["conflict", "policy_open"].includes(row.category) && (
                            <SignOff
                              runId={runId}
                              kind="exception"
                              itemKey={row.key}
                              onSaved={() => {
                                load();
                                onChange();
                              }}
                            />
                          )
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              ),
            )}
          </div>
        )}
      </Card>
    </div>
  );
}

function Check({
  runId,
  check,
  onSaved,
}: {
  runId: string;
  check: CheckRow;
  onSaved: () => void;
}) {
  return (
    <li className="px-4 py-3">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h3 className="text-xs font-semibold text-ink">{check.name}</h3>
          <p className="mt-0.5 text-[11px] text-slate-500">
            clause {check.clause}
          </p>
        </div>
        <CheckBadge status={check.status} />
      </div>

      <dl className="mt-2 grid grid-cols-3 gap-4 text-[11px]">
        <div>
          <dt className="text-slate-400">Threshold</dt>
          <dd className="tabular-nums text-slate-700">
            {check.threshold ?? "—"}
          </dd>
        </div>
        <div>
          <dt className="text-slate-400">Actual</dt>
          <dd className="tabular-nums text-slate-700">
            {check.actual ?? "—"}
          </dd>
        </div>
        <div>
          <dt className="text-slate-400">Headroom</dt>
          <dd className="tabular-nums text-slate-700">
            {check.headroom ?? "—"}
          </dd>
        </div>
      </dl>

      <p className="mt-2 text-[11px] leading-relaxed text-slate-600">
        {check.reason}
      </p>

      {check.reviewer_note && (
        <p className="mt-2 rounded bg-slate-50 px-2 py-1.5 text-[11px] text-slate-700">
          <span className="font-medium">Signed off by {check.signed_off_by}: </span>
          {check.reviewer_note}
        </p>
      )}

      {(check.status === "conditional" || check.status === "manual_review") &&
        !check.signed_off_by && (
          <SignOff runId={runId} kind="check" itemKey={check.rule_id} onSaved={onSaved} />
        )}
      {check.status === "fail" && (
        <p className="mt-2 text-[11px] text-refused">
          A failed limit cannot be signed off. It blocks a final release.
        </p>
      )}
    </li>
  );
}

/** Accept one open item, on the evidence and policy as they stand now. */
function SignOff({
  runId,
  kind,
  itemKey,
  onSaved,
}: {
  runId: string;
  kind: "check" | "exception";
  itemKey: string;
  onSaved: () => void;
}) {
  const canReview = useCanReview();
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/signoffs`, {
        kind,
        item_key: itemKey,
        rationale: note.trim(),
      });
      setNote("");
      setOpen(false);
      onSaved();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!canReview) return null;
  return (
    <div className="mt-2">
          {open ? (
            <>
              <textarea
                value={note}
                onChange={(e) => setNote(e.target.value)}
                rows={2}
                placeholder="What you confirmed, and how. Recorded against your name."
                className="w-full rounded border border-slate-300 px-2 py-1 text-xs"
              />
              {error && (
                <div className="mt-2">
                  <ErrorNote error={error} />
                </div>
              )}
              <div className="mt-2 flex justify-end gap-2">
                <Button variant="quiet" onClick={() => setOpen(false)}>
                  Cancel
                </Button>
                <Button
                  variant="primary"
                  onClick={save}
                  disabled={busy || note.trim().length < 3}
                >
                  Sign off
                </Button>
              </div>
            </>
          ) : (
            <Button variant="quiet" onClick={() => setOpen(true)}>
              Sign off with a reason
            </Button>
          )}
    </div>
  );
}
