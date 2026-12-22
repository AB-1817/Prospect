/**
 * Screen 2 - the field review.
 *
 * Split pane: the field list on the left, the page it was read from on the
 * right. Selecting a field loads the page with the quoted sentence boxed, so
 * confirming a figure is a matter of looking at it.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  //: How far a pass has got, so the button can say so. Null when idle.
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  //: Set by Stop. Checked between batches, never mid-request: a reading
  //: already paid for is allowed to finish and be saved.
  const stopped = useRef(false);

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

  // Reading one field takes tens of seconds, so a whole catalogue is tens of
  // minutes. Asking for all of it in one request meant a single call that
  // returned nothing until the end: no count moved, no row appeared, and a
  // reader could not tell work from a hang. The pass also commits once, at
  // the end, so a failure or a closed tab threw away everything read.
  //
  // The endpoint already accepts `only`, so the work is sent in small
  // batches instead. Each batch commits on the server and is loaded into the
  // table before the next goes out, which makes the progress real rather
  // than animated. The server skips fields already verified for a document,
  // so stopping and pressing the button again continues where this left off.
  const BATCH = 3;

  // Measured, not guessed: five fields read live from the Tonbo package with
  // nothing served from cache took 238.1s in total, a mean of 47.6s each,
  // ranging from 3.8s on a short exchange filing to 65.8s on the prospectus.
  // It is only ever shown as "about N minutes", because the spread is wide
  // and a free-tier key can pause mid-pass when the allowance runs down.
  const SECONDS_PER_FIELD = 48;

  async function runExtraction() {
    setBusy(true);
    setError(null);
    setRunReport(null);
    stopped.current = false;

    // Fields not yet read, in catalogue order. With no catalogue loaded,
    // fall back to asking for everything in one request as before.
    const queue = unread.map((f) => f.key);
    setProgress(queue.length ? { done: 0, total: queue.length } : null);

    const total: ExtractionRunResult = {
      documents_read: 0, fields_read: 0, conflicts_opened: 0,
      skipped: [], nothing_was_read: true,
    };
    const seen = new Set<string>();

    try {
      if (!queue.length) {
        const result = await api.post<ExtractionRunResult>(
          `/api/runs/${runId}/extraction`, {},
        );
        setRunReport(result);
      } else {
        for (let at = 0; at < queue.length; at += BATCH) {
          if (stopped.current) break;
          const batch = queue.slice(at, at + BATCH);
          const result = await api.post<ExtractionRunResult>(
            `/api/runs/${runId}/extraction`, { only: batch },
          );
          total.documents_read = Math.max(total.documents_read,
                                          result.documents_read);
          total.fields_read += result.fields_read;
          total.conflicts_opened += result.conflicts_opened;
          result.skipped.forEach((item) => {
            if (seen.has(item.document)) return;
            seen.add(item.document);
            total.skipped.push(item);
          });
          if (!result.nothing_was_read) total.nothing_was_read = false;

          setProgress({ done: Math.min(at + batch.length, queue.length),
                        total: queue.length });
          load();
          onChange();
        }
        setRunReport(total);
      }
      load();
      onChange();
    } catch (cause) {
      // Whatever was read before the failure is committed and on screen.
      setError((cause as Error).message);
      load();
    } finally {
      setBusy(false);
      setProgress(null);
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
              ? "border-assumed-25 bg-assumed-5 text-assumed"
              : "border-calculated-25 bg-calculated-5 text-calculated"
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
            <div className="flex items-center gap-2">
              {busy && progress && (
                <span
                  role="status"
                  aria-live="polite"
                  className="text-[11px] tabular-nums text-granite"
                >
                  read {progress.done} of {progress.total}
                  <span className="ml-1 text-taupe">
                    &middot; about {Math.max(1, Math.round(
                      ((progress.total - progress.done) * SECONDS_PER_FIELD)
                      / 60))} min left
                  </span>
                </span>
              )}
              {busy && (
                <Button
                  variant="quiet"
                  onClick={() => { stopped.current = true; }}
                  title="Finish the batch being read, keep everything already saved, and stop"
                >
                  Stop
                </Button>
              )}
              <Button variant="primary" onClick={runExtraction} disabled={busy}>
                {busy
                  ? progress
                    ? `Reading… ${progress.done}/${progress.total}`
                    : "Reading…"
                  : read.size > 0
                    ? "Continue extraction"
                    : "Run extraction"}
              </Button>
            </div>
          }
        >
          <div className="flex flex-wrap gap-1 border-b border-ink-10 px-4 py-2 text-[11px]">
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
                    : "text-granite hover:bg-wash"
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
            <p className="px-4 py-8 text-center text-sm text-granite">
              Nothing in this category.
            </p>
          ) : (
            <ul className="max-h-[70vh] divide-y divide-ink-10 overflow-y-auto">
              {shown.map((row) => (
                <li key={row.id}>
                  <button
                    onClick={() => setSelected(row.id)}
                    className={`block w-full px-4 py-2.5 text-left transition ${
                      selected === row.id
                        ? "bg-wash"
                        : "hover:bg-wash"
                    }`}
                  >
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="text-xs font-medium text-ink">
                        {row.label}
                      </span>
                      <StatusChip status={row.status} />
                    </div>
                    <div className="mt-1 flex items-baseline justify-between gap-3">
                      <span className="font-mono text-[11px] text-granite">
                        {row.canonical_value ?? row.raw_value ?? "—"}
                        {row.canonical_unit && ` ${row.canonical_unit}`}
                      </span>
                      <span className="text-[10px] text-taupe">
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
      <p className="px-4 py-8 text-center text-sm text-granite">
        Every field in the catalogue has been attempted.
      </p>
    );
  }
  return (
    <ul className="max-h-[70vh] divide-y divide-ink-10 overflow-y-auto">
      {fields.map((field) => (
        <li key={field.key} className="px-4 py-2.5">
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-xs text-granite">{field.label}</span>
            <span className="text-[10px] text-taupe">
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
      className="border-t border-ink-10 px-4 py-2"
      onToggle={(e) => (e.currentTarget as HTMLDetailsElement).open && load()}
    >
      <summary className="cursor-pointer text-[11px] font-medium text-granite">
        Why these pages
      </summary>
      {error && (
        <div className="mt-2">
          <ErrorNote error={error} />
        </div>
      )}
      {open && !routing && !error && (
        <p className="mt-2 text-[11px] text-granite">Routing&hellip;</p>
      )}
      {routing && (
        <div className="mt-2 text-[11px]">
          <p className="text-granite">
            {routing.why}
            {routing.keywords.length > 0 && (
              <>
                {" "}
                Keywords: <Mono>{routing.keywords.join(", ")}</Mono>.
              </>
            )}
          </p>
          <table className="mt-2 w-full text-left">
            <tbody className="divide-y divide-ink-10">
              {routing.pages.map((page) => (
                <tr key={page.printed_page} className={page.shown_to_the_model ? "" : "text-taupe"}>
                  <td className="py-1 pr-2 tabular-nums">{page.rank}</td>
                  <td className="py-1 pr-2">p.{page.printed_page}</td>
                  <td className="py-1 pr-2">
                    {page.shown_to_the_model ? "shown to the model" : "not shown"}
                  </td>
                  <td className="py-1 text-granite">
                    {page.columns.length > 0
                      ? `columns: ${page.columns.map((c) => c.period).join(", ")}`
                      : "no dated columns found"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-1 text-granite">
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
          <dt className="text-taupe">As read</dt>
          <dd className="font-mono text-ink">
            {field.raw_value ?? "—"}
          </dd>
        </div>
        <div>
          <dt className="text-taupe">Canonical</dt>
          <dd className="font-mono text-ink">
            {field.canonical_value ?? "—"}{" "}
            {field.canonical_unit ?? ""}
          </dd>
        </div>
        <div>
          <dt className="text-taupe">Period</dt>
          <dd className="text-ink">{field.period ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-taupe">Model confidence</dt>
          <dd
            className="text-ink"
            title="Confidence is recorded but confers no authority. The gate decides."
          >
            {field.model_confidence === null
              ? "—"
              : field.model_confidence.toFixed(2)}
          </dd>
        </div>
      </dl>

      {field.missing_reason && (
        <p className="border-t border-ink-10 px-4 py-2 text-xs text-granite">
          {field.missing_reason}
        </p>
      )}

      {cell && (
        <p
          className={`border-t border-ink-10 px-4 py-2 text-xs ${
            cell.status === "proven" ? "text-calculated" : "text-refused"
          }`}
        >
          {cell.status === "proven" ? "Cell proved: " : "Cell refused: "}
          {cell.reason}
        </p>
      )}
      {secondReader && (
        <p className="border-t border-ink-10 px-4 py-2 text-[11px] text-granite">
          A second model, <Mono>{secondReader}</Mono>, read the page separately and agreed.
        </p>
      )}

      <RoutedPages runId={runId} field={field} />

      {field.gate_report && (
        <details className="border-t border-ink-10 px-4 py-2">
          <summary className="cursor-pointer text-[11px] font-medium text-granite">
            Verification gate
          </summary>
          <pre className="mt-2 max-h-48 overflow-auto rounded bg-wash p-2 font-mono text-[10px] text-granite">
            {JSON.stringify(field.gate_report, null, 2)}
          </pre>
        </details>
      )}

      {earlier.length > 0 && (
        <p className="border-t border-ink-10 px-4 py-2 text-[11px] text-granite">
          Other readings kept on the record:{" "}
          {earlier.map((r) => `${r.raw_value ?? "nothing found"} (${r.status})`).join(", ")}
        </p>
      )}

      {canReview && (
      <div className="border-t border-ink-10 px-4 py-3">
        <div className="mb-2 flex items-center gap-2">
          <ProvenanceLabel kind="extracted" />
          <span className="text-[11px] text-taupe">
            a correction must point at the page that supports it, and is checked the same way
          </span>
        </div>
        <div className="grid gap-2 sm:grid-cols-[1fr_120px]">
          <input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="Corrected value"
            className="rounded border border-ink-15 px-2 py-1 text-xs"
          />
          <input
            value={unit}
            onChange={(e) => setUnit(e.target.value)}
            placeholder="Unit"
            title="A numeric correction must state its unit."
            className="rounded border border-ink-15 px-2 py-1 font-mono text-xs"
          />
        </div>
        <div className="mt-2 grid gap-2 sm:grid-cols-[1fr_120px]">
          <select
            value={documentId}
            aria-label="Document that states the value"
            onChange={(e) => setDocumentId(e.target.value ? Number(e.target.value) : "")}
            className="min-w-0 rounded border border-ink-15 px-2 py-1 text-xs"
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
            className="rounded border border-ink-15 px-2 py-1 text-xs"
          />
        </div>
        <textarea
          value={quote}
          onChange={(e) => setQuote(e.target.value)}
          placeholder="The sentence or table row, as printed"
          rows={2}
          className="mt-2 w-full rounded border border-ink-15 px-2 py-1 text-xs"
        />
        <textarea
          value={rationale}
          onChange={(e) => setRationale(e.target.value)}
          placeholder="Why, in your own words. This is recorded against your name."
          rows={2}
          className="mt-2 w-full rounded border border-ink-15 px-2 py-1 text-xs"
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
