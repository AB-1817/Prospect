/**
 * Screen 2 - the field review.
 *
 * Split pane: the field list on the left, the page it was read from on the
 * right. Selecting a field loads the page with the quoted sentence boxed, so
 * confirming a figure is a matter of looking at it.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import type { CatalogueField, FieldRow, FieldStatus } from "../lib/types";
import {
  Button,
  Card,
  ErrorNote,
  Mono,
  ProvenanceLabel,
  Spinner,
  StatusChip,
} from "../components/primitives";
import { PageViewer, type Citation } from "../components/PageViewer";

type Filter = "all" | FieldStatus | "unread";

export function Extraction({
  runId,
  onChange,
}: {
  runId: string;
  onChange: () => void;
}) {
  const [rows, setRows] = useState<FieldRow[] | null>(null);
  const [catalogue, setCatalogue] = useState<CatalogueField[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api
      .get<FieldRow[]>(`/api/runs/${runId}/fields`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
    api
      .get<{ fields: CatalogueField[] }>(`/api/runs/${runId}/catalogue`)
      .then((body) => setCatalogue(body.fields))
      .catch(() => undefined);
  }, [runId]);

  useEffect(load, [load]);

  const read = useMemo(
    () => new Set((rows ?? []).map((r) => r.field_key)),
    [rows],
  );

  const unread = useMemo(
    () => catalogue.filter((f) => !read.has(f.key)),
    [catalogue, read],
  );

  const shown = useMemo(() => {
    const list = (rows ?? []).filter((r) => r.pass_index === 1);
    if (filter === "all" || filter === "unread") return list;
    return list.filter((r) => r.status === filter);
  }, [rows, filter]);

  const active = (rows ?? []).find(
    (r) => r.field_key === selected && r.pass_index === 1,
  );
  const secondPass = (rows ?? []).find(
    (r) => r.field_key === selected && r.pass_index === 2,
  );

  const citation: Citation | null = active
    ? {
        documentId: active.document_id,
        documentName: active.document_name ?? "",
        page: active.page,
        quote: active.quote ?? "",
        bbox: active.bbox,
      }
    : null;

  async function runExtraction() {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/extraction`, {});
      load();
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const counts = useMemo(() => {
    const out: Record<string, number> = {};
    (rows ?? [])
      .filter((r) => r.pass_index === 1)
      .forEach((r) => {
        out[r.status] = (out[r.status] ?? 0) + 1;
      });
    return out;
  }, [rows]);

  return (
    <div className="space-y-4">
      {error && <ErrorNote error={error} />}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,520px)]">
        <Card
          title="Extracted fields"
          subtitle="Each row is one reading. A reading is never edited; a correction is recorded beside it."
          right={
            <Button variant="primary" onClick={runExtraction} disabled={busy}>
              {busy ? "Reading…" : "Run extraction"}
            </Button>
          }
        >
          <div className="flex flex-wrap gap-1 border-b border-slate-150 px-4 py-2 text-[11px]">
            {(
              [
                ["all", `all ${(rows ?? []).filter((r) => r.pass_index === 1).length}`],
                ["verified", `verified ${counts.verified ?? 0}`],
                ["failed", `rejected ${counts.failed ?? 0}`],
                ["missing", `not found ${counts.missing ?? 0}`],
                ["unread", `not yet read ${unread.length}`],
              ] as Array<[Filter, string]>
            ).map(([key, label]) => (
              <button
                key={key}
                onClick={() => setFilter(key)}
                className={`rounded px-2 py-1 transition ${
                  filter === key
                    ? "bg-ink text-white"
                    : "text-slate-600 hover:bg-slate-100"
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          {rows === null ? (
            <Spinner />
          ) : filter === "unread" ? (
            <UnreadList fields={unread} />
          ) : shown.length === 0 ? (
            <p className="px-4 py-8 text-center text-sm text-slate-500">
              Nothing in this category.
            </p>
          ) : (
            <ul className="max-h-[70vh] divide-y divide-slate-100 overflow-y-auto">
              {shown.map((row) => (
                <li key={row.id}>
                  <button
                    onClick={() => setSelected(row.field_key)}
                    className={`block w-full px-4 py-2.5 text-left transition ${
                      selected === row.field_key
                        ? "bg-slate-100"
                        : "hover:bg-slate-50"
                    }`}
                  >
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="text-xs font-medium text-ink">
                        {row.label}
                      </span>
                      <StatusChip status={row.status} />
                    </div>
                    <div className="mt-1 flex items-baseline justify-between gap-3">
                      <span className="font-mono text-[11px] text-slate-500">
                        {row.canonical_value ?? row.raw_value ?? "—"}
                        {row.canonical_unit && ` ${row.canonical_unit}`}
                      </span>
                      <span className="text-[10px] text-slate-400">
                        {row.page !== null
                          ? `p.${row.page}`
                          : row.missing_reason
                            ? "no page"
                            : ""}
                        {row.criticality === "critical" && " · critical"}
                      </span>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <div className="space-y-4">
          <Card className="min-h-[360px] overflow-hidden">
            <PageViewer citation={citation} />
          </Card>

          {active && (
            <FieldDetail
              runId={runId}
              field={active}
              secondPass={secondPass}
              onSaved={() => {
                load();
                onChange();
              }}
            />
          )}
        </div>
      </div>
    </div>
  );
}

function UnreadList({ fields }: { fields: CatalogueField[] }) {
  if (fields.length === 0) {
    return (
      <p className="px-4 py-8 text-center text-sm text-slate-500">
        Every field in the catalogue has been attempted.
      </p>
    );
  }
  return (
    <ul className="max-h-[70vh] divide-y divide-slate-100 overflow-y-auto">
      {fields.map((field) => (
        <li key={field.key} className="px-4 py-2.5">
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-xs text-slate-600">{field.label}</span>
            <span className="text-[10px] text-slate-400">
              {field.source}
              {field.criticality === "critical" && " · critical"}
            </span>
          </div>
          <Mono>{field.key}</Mono>
        </li>
      ))}
    </ul>
  );
}

function FieldDetail({
  runId,
  field,
  secondPass,
  onSaved,
}: {
  runId: string;
  field: FieldRow;
  secondPass?: FieldRow;
  onSaved: () => void;
}) {
  const [value, setValue] = useState("");
  const [unit, setUnit] = useState(field.canonical_unit ?? "");
  const [rationale, setRationale] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setValue("");
    setUnit(field.canonical_unit ?? "");
    setRationale("");
    setError(null);
  }, [field.id, field.canonical_unit]);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/fields/${field.field_key}/decision`, {
        override_value: value.trim(),
        override_unit: unit.trim() || null,
        rationale: rationale.trim(),
      });
      setValue("");
      setRationale("");
      onSaved();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title={field.label} subtitle={field.field_key}>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 px-4 py-3 text-xs">
        <div>
          <dt className="text-slate-400">As read</dt>
          <dd className="font-mono text-slate-700">
            {field.raw_value ?? "—"}
          </dd>
        </div>
        <div>
          <dt className="text-slate-400">Canonical</dt>
          <dd className="font-mono text-slate-700">
            {field.canonical_value ?? "—"}{" "}
            {field.canonical_unit ?? ""}
          </dd>
        </div>
        <div>
          <dt className="text-slate-400">Period</dt>
          <dd className="text-slate-700">{field.period ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-slate-400">Model confidence</dt>
          <dd
            className="text-slate-700"
            title="Confidence is recorded but confers no authority. The gate decides."
          >
            {field.model_confidence === null
              ? "—"
              : field.model_confidence.toFixed(2)}
          </dd>
        </div>
      </dl>

      {field.missing_reason && (
        <p className="border-t border-slate-150 px-4 py-2 text-xs text-slate-600">
          {field.missing_reason}
        </p>
      )}

      {field.gate_report && (
        <details className="border-t border-slate-150 px-4 py-2">
          <summary className="cursor-pointer text-[11px] font-medium text-slate-600">
            Verification gate
          </summary>
          <pre className="mt-2 max-h-48 overflow-auto rounded bg-slate-50 p-2 font-mono text-[10px] text-slate-600">
            {JSON.stringify(field.gate_report, null, 2)}
          </pre>
        </details>
      )}

      {secondPass && (
        <p className="border-t border-slate-150 px-4 py-2 text-[11px] text-slate-600">
          Read a second time, independently:{" "}
          <Mono>{secondPass.raw_value ?? "nothing found"}</Mono>. A critical
          field is read twice and any disagreement is raised rather than
          averaged.
        </p>
      )}

      <div className="border-t border-slate-150 px-4 py-3">
        <div className="mb-2 flex items-center gap-2">
          <ProvenanceLabel kind="extracted" />
          <span className="text-[11px] text-slate-400">
            correcting this records a decision; the reading above stays
          </span>
        </div>
        <div className="grid gap-2 sm:grid-cols-[1fr_120px]">
          <input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Corrected value"
            className="rounded border border-slate-300 px-2 py-1 text-xs"
          />
          <input
            value={unit}
            onChange={(e) => setUnit(e.target.value)}
            placeholder="Unit"
            title="A numeric correction must state its unit."
            className="rounded border border-slate-300 px-2 py-1 font-mono text-xs"
          />
        </div>
        <textarea
          value={rationale}
          onChange={(e) => setRationale(e.target.value)}
          placeholder="Why, in your own words. This is recorded against your name."
          rows={2}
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
            onClick={save}
            disabled={busy || !value.trim() || rationale.trim().length < 3}
          >
            Record correction
          </Button>
        </div>
      </div>
    </Card>
  );
}
