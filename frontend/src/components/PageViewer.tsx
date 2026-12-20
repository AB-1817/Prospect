/**
 * The page behind a citation.
 *
 * This is the component that turns a claim into something checkable. It shows
 * the page the figure was read from, with the quoted sentence boxed on it, so
 * a reviewer confirms a number by looking rather than by trusting.
 *
 * Where the server refuses the page because the document is classified above
 * the caller's role, the refusal is shown as what it is, not as a broken
 * image.
 */

import { useEffect, useState } from "react";
import { api, pageImagePath } from "../lib/api";
import type { BBox } from "../lib/types";
import { Mono } from "./primitives";

export interface Citation {
  documentId: number | null;
  documentName: string;
  page: number | null;
  quote: string;
  bbox?: BBox | null;
}

export function PageViewer({ citation }: { citation: Citation | null }) {
  const [src, setSrc] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setSrc(null);
    setError(null);
    if (!citation || citation.documentId === null || citation.page === null) {
      return;
    }
    let revoked: string | null = null;
    let stale = false;
    setLoading(true);

    // Fetched rather than set as a plain src, because the session travels in
    // a header and the server's refusal carries a message worth showing.
    api
      .blob(pageImagePath(citation.documentId, citation.page, citation.bbox))
      .then((blob) => {
        if (stale) return;
        revoked = URL.createObjectURL(blob);
        setSrc(revoked);
      })
      .catch((cause: Error) => !stale && setError(cause.message))
      .finally(() => !stale && setLoading(false));

    return () => {
      stale = true;
      if (revoked) URL.revokeObjectURL(revoked);
    };
  }, [citation]);

  if (!citation) {
    return (
      <div className="flex h-full items-center justify-center p-8 text-center text-sm text-granite">
        Select a field to see the page it was read from.
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <header className="border-b border-ink/10 px-4 py-3">
        <p className="text-xs font-semibold text-ink">
          {citation.documentName || "Source document"}
          {citation.page !== null && (
            <span className="ml-2 font-normal text-granite">
              printed page {citation.page}
            </span>
          )}
        </p>
        {citation.quote && (
          <blockquote className="mt-2 border-l-2 border-amber-400 bg-amber-50 px-2 py-1.5 text-xs italic text-ink">
            &ldquo;{citation.quote}&rdquo;
          </blockquote>
        )}
        {!citation.bbox && citation.quote && (
          <p className="mt-1.5 text-[11px] text-granite">
            The sentence was matched but its position on the page was not
            recorded, so nothing is highlighted below.
          </p>
        )}
      </header>

      <div className="flex-1 overflow-auto bg-wash p-3">
        {loading && (
          <p className="py-8 text-center text-sm text-granite">
            Rendering the page&hellip;
          </p>
        )}
        {error && (
          <div className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
            {error}
          </div>
        )}
        {src && (
          <img
            src={src}
            alt={`Page ${citation.page} of ${citation.documentName}`}
            className="mx-auto w-full max-w-2xl rounded border border-ink/15 bg-raised shadow-sm"
          />
        )}
        {!loading && !error && !src && citation.documentId === null && (
          <p className="py-8 text-center text-xs text-granite">
            This value did not come from a document page.
            {citation.documentName && (
              <>
                {" "}
                Its origin is <Mono>{citation.documentName}</Mono>.
              </>
            )}
          </p>
        )}
      </div>
    </div>
  );
}
