/** Screen 1 - the document register. */

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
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
  const fileInput = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    api
      .get<DocumentRow[]>(`/api/runs/${runId}/documents`)
      .then(setRows)
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  useEffect(load, [load]);

  async function ingestBundled() {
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

  async function upload(files: FileList) {
    setBusy(true);
    setError(null);
    const body = new FormData();
    Array.from(files).forEach((file) => body.append("files", file));
    try {
      const response = await fetch(`/api/runs/${runId}/documents`, {
        method: "POST",
        body,
        headers: {
          "X-Prospect-Role": localStorage.getItem("prospect.role") ?? "reviewer",
          "X-Prospect-User": localStorage.getItem("prospect.user") ?? "Reviewer",
        },
      });
      if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error((detail as { detail?: string }).detail ?? "upload failed");
      }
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
            <Button variant="primary" onClick={ingestBundled} disabled={busy}>
              Register bundled sources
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
