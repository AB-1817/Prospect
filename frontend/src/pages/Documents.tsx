/** Screen 1 - the document register. */

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { useCanReview } from "../lib/session";
import type { DocumentRow } from "../lib/types";
import {
  Button,
  Card,
  Empty,
  ErrorNote,
  Mono,
  Spinner,
} from "../components/primitives";

const RANK_NOTE: Record<number, string> = {
  1: "Red Herring Prospectus - the primary source",
  2: "Exchange filing, rating rationale or price band advertisement",
  3: "Anchor allocation intimation",
  4: "Internal policy or exposure position",
  5: "Approved public snapshot",
  6: "Template or previous note",
};

/** Templates and the bank's own papers supply no figure about the issuer. */
const NOT_EVIDENCE = new Set(["template", "previous_note", "policy", "exposure"]);

export function Documents({
  runId,
  onChange,
}: {
  runId: string;
  onChange: () => void;
}) {
  const [rows, setRows] = useState<DocumentRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [dating, setDating] = useState<DocumentRow | null>(null);
  const [date, setDate] = useState("");
  const [why, setWhy] = useState("");
  const canReview = useCanReview();
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api
      .get<DocumentRow[]>(`/api/runs/${runId}/documents`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  useEffect(load, [load]);

  async function ingestBundled() {
    // It drops sixteen documents about a different issuer into this case,
    // which is not what someone exploring their own upload expects.
    if (rows && rows.length > 0 &&
        !window.confirm(
          "This adds the 16 bundled Tonbo Imaging documents to this case, " +
          "alongside the files already here. It is meant for the Tonbo " +
          "demonstration, not for a case of your own. Add them?"))
      return;
    setBusy(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/documents/ingest-bundled`);
      load();
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function recordDate() {
    if (!dating) return;
    setError(null);
    try {
      await api.put(`/api/runs/${runId}/documents/${dating.id}/publication-date`, {
        published_on: date,
        rationale: why,
      });
      setDating(null);
      setDate("");
      setWhy("");
      load();
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  async function upload(files: FileList) {
    setBusy(true);
    setError(null);
    const body = new FormData();
    Array.from(files).forEach((file) => body.append("files", file));
    try {
      await api.upload(`/api/runs/${runId}/documents`, body);
      load();
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  return (
    <div className="space-y-4">
      {error && <ErrorNote error={error} />}

      <Card
        title="Document register"
        subtitle="Each file is stored by the SHA-256 of its bytes, so a second copy of the same document is recognised rather than registered twice."
        right={
          <div className="flex gap-2">
            <input
              ref={fileInput}
              type="file"
              multiple
              className="hidden"
              onChange={(e) => e.target.files && upload(e.target.files)}
            />
            <Button onClick={() => fileInput.current?.click()} disabled={busy}>
              Upload files
            </Button>
            <Button
              variant={rows && rows.length > 0 ? "default" : "primary"}
              onClick={ingestBundled}
              disabled={busy}
              title="Registers the supplied Tonbo Imaging package from data/sources"
            >
              Register the bundled Tonbo case
            </Button>
          </div>
        }
      >
        {rows === null ? (
          <Spinner />
        ) : rows.length === 0 ? (
          <Empty>
            No documents yet. Register the bundled sources to work the Tonbo
            case, or upload your own.
          </Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-150 text-[11px] uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">Document</th>
                  <th className="px-4 py-2 font-medium">Type</th>
                  <th className="px-4 py-2 font-medium">Published</th>
                  <th className="px-4 py-2 font-medium">Rank</th>
                  <th className="px-4 py-2 font-medium">Classification</th>
                  <th className="px-4 py-2 font-medium text-right">Pages</th>
                  <th className="px-4 py-2 font-medium">State</th>
                  <th className="px-4 py-2 font-medium">Checksum</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {rows.map((row) => (
                  <tr key={row.id} className="hover:bg-slate-50">
                    <td className="px-4 py-2">
                      <span className="font-medium text-ink">
                        {row.file_name}
                      </span>
                      <span className="ml-2 font-mono text-[10px] text-slate-400">
                        {row.doc_id}
                      </span>
                      {row.source_owner && (
                        <p className="text-[11px] text-slate-500">
                          {row.source_owner}
                          {row.retrieved_at && ` · ${row.retrieved_at}`}
                        </p>
                      )}
                    </td>
                    <td className="px-4 py-2 text-slate-600">{row.doc_type}</td>
                    <td className="px-4 py-2" title={row.published_basis ?? undefined}>
                      <span className="tabular-nums text-slate-600">
                        {row.published_on ?? (NOT_EVIDENCE.has(row.doc_type) ? "—" : "unknown")}
                      </span>
                      {!row.admissible && !NOT_EVIDENCE.has(row.doc_type) && (
                        <span title={row.excluded_because} className="block text-[11px] text-assumed">
                          {row.published_on ? "not used: after the decision date" : "not used until dated"}
                        </span>
                      )}
                      {row.published_on === null && canReview && !NOT_EVIDENCE.has(row.doc_type) && (
                        <button
                          onClick={() => setDating(row)}
                          className="block text-[11px] text-slate-500 underline-offset-2 hover:text-ink hover:underline"
                        >
                          Record a date
                        </button>
                      )}
                    </td>
                    <td className="px-4 py-2" title={RANK_NOTE[row.rank]}>
                      <span className="tabular-nums">{row.rank}</span>
                    </td>
                    <td className="px-4 py-2">
                      <span
                        className={
                          row.readable ? "text-slate-600" : "text-assumed"
                        }
                        title={
                          row.readable
                            ? undefined
                            : "Your role may see that this document exists, but not its contents."
                        }
                      >
                        {row.confidentiality}
                        {!row.readable && " · not readable by you"}
                      </span>
                    </td>
                    <td className="px-4 py-2 text-right tabular-nums text-slate-600">
                      {row.page_count || "—"}
                    </td>
                    <td className="px-4 py-2">
                      {row.is_scanned ? (
                        <span
                          className="text-assumed"
                          title="No text layer. Nothing in the outputs rests on this document until it is read optically."
                        >
                          scanned
                        </span>
                      ) : (
                        <span className="text-slate-600">{row.parse_state}</span>
                      )}
                    </td>
                    <td className="px-4 py-2">
                      <Mono>{row.checksum_sha256.slice(0, 12)}</Mono>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {dating && (
        <Card title={`When was ${dating.file_name} first public?`}>
          <div className="flex flex-wrap items-center gap-2 px-4 py-3 text-xs">
            <input
              type="date"
              aria-label="Publication date"
              value={date}
              onChange={(e) => setDate(e.target.value)}
              className="rounded border border-slate-300 px-2 py-1"
            />
            <input
              value={why}
              onChange={(e) => setWhy(e.target.value)}
              placeholder="Where this date comes from"
              className="flex-1 rounded border border-slate-300 px-2 py-1"
            />
            <Button variant="quiet" onClick={() => setDating(null)}>
              Cancel
            </Button>
            <Button onClick={recordDate} disabled={!date || why.trim().length < 3}>
              Record
            </Button>
          </div>
        </Card>
      )}

      <Card title="Source hierarchy">
        <ol className="divide-y divide-slate-100 text-xs">
          {Object.entries(RANK_NOTE).map(([rank, note]) => (
            <li key={rank} className="flex gap-3 px-4 py-2">
              <span className="w-4 font-mono text-slate-400">{rank}</span>
              <span className="text-slate-600">{note}</span>
            </li>
          ))}
        </ol>
        <p className="border-t border-slate-150 px-4 py-2 text-[11px] text-slate-500">
          Where two documents give different values for the same field, the
          higher-ranked one is suggested. It is never selected: a person
          chooses, and the choice is recorded against their name.
        </p>
      </Card>
    </div>
  );
}
