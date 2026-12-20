/**
 * Screen 2 - the field review.
 *
 * Split pane: the field list on the left, the page it was read from on the
 * right. Selecting a field loads the page with the quoted sentence boxed, so
 * confirming a figure is a matter of looking at it.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { useCanReview } from "../lib/session";
import type {
  CatalogueField,
  CellProof,
  DocumentRow,
  FieldRow,
  FieldStatus,
  Routing,
} from "../lib/types";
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

type SkippedDocument = {
  document: string;
  reason: string;
};

type ExtractionRunResult = {
  documents_read: number;
  fields_read: number;
  conflicts_opened: number;
  skipped: SkippedDocument[];
  nothing_was_read: boolean;
};

export function Extraction({
  runId,
  onChange,
}: {
  runId: string;
  onChange: () => void;
}) {
  const [rows, setRows] = useState<FieldRow[] | null>(null);
  const [documents, setDocuments] = useState<DocumentRow[]>([]);
  const [catalogue, setCatalogue] = useState<CatalogueField[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [error, setError] = useState<string | null>(null);
  const [runReport, setRunReport] = useState<ExtractionRunResult | null>(null);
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
    api
      .get<DocumentRow[]>(`/api/runs/${runId}/documents`)
      .then(setDocuments)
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

  // One row per field and document: the newest reading. A later pass may
  // re-read a field that failed, and pass two is an independent second look.
  const readings = useMemo(() => {
    const newest = new Map<string, FieldRow>();
    (rows ?? []).forEach((r) => {
      const key = `${r.field_key}|${r.document_id}`;
      const held = newest.get(key);
      if (!held || r.id > held.id) newest.set(key, r);
    });
    return [...newest.values()];
  }, [rows]);

  const shown = useMemo(() => {
    const list = readings;
    if (filter === "all" || filter === "unread") return list;
    return list.filter((r) => r.status === filter);
  }, [readings, filter]);

  const active = readings.find((r) => r.id === selected);
  const earlier = (rows ?? []).filter(
    (r) =>
      active &&
      r.field_key === active.field_key &&
      r.document_id === active.document_id &&
      r.id !== active.id,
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
    setRunReport(null);
    try {
      const result = await api.post<ExtractionRunResult>(
        `/api/runs/${runId}/extraction`,
        {},
      );
      setRunReport(result);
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
    readings.forEach((r) => {
      out[r.status] = (out[r.status] ?? 0) + 1;
    });
    return out;
  }, [readings]);

  return (
    <div className="space-y-4">
      {error && <ErrorNote error={error} />}
      {runReport && (
        <div
          role="status"
          className={`rounded border px-3 py-2 text-xs ${
            runReport.nothing_was_read
              ? "border-amber-200 bg-amber-50 text-amber-900"
              : "border-emerald-200 bg-emerald-50 text-emerald-900"
          }`}
        >
          <div className="flex items-start justify-between gap-3">
            <p className="font-medium">
              {runReport.nothing_was_read
                ? "Nothing was read from any document in this case."
                : `Read ${runReport.fields_read} field(s) across ${runReport.documents_read} document(s)` +
                  (runReport.conflicts_opened > 0
                    ? `; opened ${runReport.conflicts_opened} conflict(s).`
                    : ".")}
            </p>
            <button
              type="button"
              onClick={() => setRunReport(null)}
              className="text-[11px] underline opacity-75 hover:opacity-100"
            >
              dismiss
            </button>
          </div>
          {runReport.skipped.length > 0 && (
            <ul className="mt-1.5 list-disc space-y-0.5 pl-4">
              {runReport.skipped.map((item) => (
                <li key={item.document}>
                  <span className="font-medium">{item.document}</span>:{" "}
                  {item.reason}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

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
                ["all", `all ${readings.length}`],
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
                    onClick={() => setSelected(row.id)}
                    className={`block w-full px-4 py-2.5 text-left transition ${
                      selected === row.id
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
              earlier={earlier}
              documents={documents}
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

/** Why this field was shown the pages it was shown. Reads nothing. */
function RoutedPages({ runId, field }: { runId: string; field: FieldRow }) {
  const [routing, setRouting] = useState<Routing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    setRouting(null);
    setError(null);
    setOpen(false);
  }, [field.id]);

  function load() {
    setOpen(true);
    if (routing || !field.document_id) return;
    api
      .get<Routing>(
        `/api/runs/${runId}/fields/${field.field_key}/routing?document_id=${field.document_id}`,
      )
      .then(setRouting)
      .catch((cause) => setError((cause as Error).message));
  }

  if (!field.document_id) return null;
  return (
    <details
      className="border-t border-slate-150 px-4 py-2"
      onToggle={(e) => (e.currentTarget as HTMLDetailsElement).open && load()}
    >
      <summary className="cursor-pointer text-[11px] font-medium text-slate-600">
        Why these pages
      </summary>
      {error && (
        <div className="mt-2">
          <ErrorNote error={error} />
        </div>
      )}
      {open && !routing && !error && (
        <p className="mt-2 text-[11px] text-slate-500">Routing&hellip;</p>
      )}
      {routing && (
        <div className="mt-2 text-[11px]">
          <p className="text-slate-600">
            {routing.why}
            {routing.keywords.length > 0 && (
              <>
                {" "}
                Keywords: <Mono>{routing.keywords.join(", ")}</Mono>.
              </>
            )}
          </p>
          <table className="mt-2 w-full text-left">
            <tbody className="divide-y divide-slate-100">
              {routing.pages.map((page) => (
                <tr key={page.printed_page} className={page.shown_to_the_model ? "" : "text-slate-400"}>
                  <td className="py-1 pr-2 tabular-nums">{page.rank}</td>
                  <td className="py-1 pr-2">p.{page.printed_page}</td>
                  <td className="py-1 pr-2">
                    {page.shown_to_the_model ? "shown to the model" : "not shown"}
                  </td>
                  <td className="py-1 text-slate-500">
                    {page.columns.length > 0
                      ? `columns: ${page.columns.map((c) => c.period).join(", ")}`
                      : "no dated columns found"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-slate-500">
            Nothing here reads the document again or changes a stored reading.
          </p>
        </div>
      )}
    </details>
  );
}

function FieldDetail({
  runId,
  field,
  earlier,
  documents,
  onSaved,
}: {
  runId: string;
  field: FieldRow;
  earlier: FieldRow[];
  documents: DocumentRow[];
  onSaved: () => void;
}) {
  const [value, setValue] = useState("");
  const [unit, setUnit] = useState(field.canonical_unit ?? "");
  const [rationale, setRationale] = useState("");
  const [documentId, setDocumentId] = useState<number | "">(field.document_id ?? "");
  const [page, setPage] = useState(field.page === null ? "" : String(field.page));
  const [quote, setQuote] = useState("");
  const canReview = useCanReview();
  const cell = field.gate_report?.cell as CellProof | null | undefined;
  const secondReader = field.gate_report?.second_reader as string | null | undefined;
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setValue("");
    setUnit(field.canonical_unit ?? "");
    setRationale("");
    setDocumentId(field.document_id ?? "");
    setPage(field.page === null ? "" : String(field.page));
    setQuote("");
    setError(null);
  }, [field.id, field.canonical_unit, field.document_id, field.page]);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/fields/${field.field_key}/decision`, {
        override_value: value.trim(),
        override_unit: unit.trim() || null,
        evidence: { document_id: documentId, page: Number(page), quote: quote.trim() },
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

      {cell && (
        <p
          className={`border-t border-slate-150 px-4 py-2 text-xs ${
            cell.status === "proven" ? "text-calculated" : "text-refused"
          }`}
        >
          {cell.status === "proven" ? "Cell proved: " : "Cell refused: "}
          {cell.reason}
        </p>
      )}
      {secondReader && (
        <p className="border-t border-slate-150 px-4 py-2 text-[11px] text-slate-600">
          A second model, <Mono>{secondReader}</Mono>, read the page separately and agreed.
        </p>
      )}

      <RoutedPages runId={runId} field={field} />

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

      {earlier.length > 0 && (
        <p className="border-t border-slate-150 px-4 py-2 text-[11px] text-slate-600">
          Other readings kept on the record:{" "}
          {earlier.map((r) => `${r.raw_value ?? "nothing found"} (${r.status})`).join(", ")}
        </p>
      )}

      {canReview && (
      <div className="border-t border-slate-150 px-4 py-3">
        <div className="mb-2 flex items-center gap-2">
          <ProvenanceLabel kind="extracted" />
          <span className="text-[11px] text-slate-400">
            a correction must point at the page that supports it, and is checked the same way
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
        <div className="mt-2 grid gap-2 sm:grid-cols-[1fr_120px]">
          <select
            value={documentId}
            aria-label="Document that states the value"
            onChange={(e) => setDocumentId(e.target.value ? Number(e.target.value) : "")}
            className="min-w-0 rounded border border-slate-300 px-2 py-1 text-xs"
          >
            <option value="">Document that states it</option>
            {documents
              .filter((d) => d.readable && d.file_name.toLowerCase().endsWith(".pdf"))
              .map((d) => (
                <option key={d.id} value={d.id}>
                  {d.file_name}
                </option>
              ))}
          </select>
          <input
            value={page}
            onChange={(e) => setPage(e.target.value.replace(/\D/g, ""))}
            placeholder="Printed page"
            inputMode="numeric"
            className="rounded border border-slate-300 px-2 py-1 text-xs"
          />
        </div>
        <textarea
          value={quote}
          onChange={(e) => setQuote(e.target.value)}
          placeholder="The sentence or table row, as printed"
          rows={2}
          className="mt-2 w-full rounded border border-slate-300 px-2 py-1 text-xs"
        />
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
            disabled={
              busy || !value.trim() || documentId === "" || !page || !quote.trim() ||
              rationale.trim().length < 3
            }
          >
            Record correction
          </Button>
        </div>
      </div>
      )}
    </Card>
  );
}
