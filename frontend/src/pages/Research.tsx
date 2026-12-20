/**
 * IPO Research — evidence-based document intelligence.
 *
 * A separate, optional feature. Nothing on the other nine screens depends on
 * it, and with `RAG_ENABLED` unset the server answers that it is switched off
 * and this screen says so plainly instead of failing.
 *
 * The screen is built around three refusals, because they are what make it
 * safe to put in front of an investment committee:
 *
 *   1. A question asking for a *stated figure* or a *computed metric* is not
 *      answered here. The screen says which screen owns it and why, and still
 *      shows the surrounding passages as context.
 *   2. Finding nothing is reported as finding nothing. "The documents were
 *      searched and nothing relevant was found" is a different sentence from
 *      "the documents say there is nothing", and they are never merged.
 *   3. A passage classified above public is retrieved and shown to a reviewer
 *      with its citation, but it is never sent to a language model, and the
 *      answer says how many were held back.
 *
 * Every passage is clickable through to the page image it came from, which is
 * the same standard the Extraction screen holds a figure to.
 */

import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import type {
  ResearchAnswer,
  ResearchEvidence,
  ResearchStatus,
} from "../lib/types";
import { Button, Card, Empty, ErrorNote, Mono, Spinner, Stat } from "../components/primitives";
import { PageViewer, type Citation } from "../components/PageViewer";

const EXAMPLES = [
  "What does the company disclose about related party transactions?",
  "Which legal proceedings involve the promoters?",
  "What are the risk factors relating to the company's customers?",
  "Why did the profit after tax change in FY2026?",
];

export function Research({ runId }: { runId: string }) {
  const [status, setStatus] = useState<ResearchStatus | null>(null);
  const [question, setQuestion] = useState("");
  const [synthesise, setSynthesise] = useState(false);
  const [answer, setAnswer] = useState<ResearchAnswer | null>(null);
  const [asking, setAsking] = useState(false);
  const [reindexing, setReindexing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState<Citation | null>(null);

  const load = useCallback(() => {
    api
      .get<ResearchStatus>(`/api/runs/${runId}/research/status`)
      .then(setStatus)
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  useEffect(load, [load]);

  async function ask(text: string) {
    const q = text.trim();
    if (q.length < 3) return;
    setAsking(true);
    setError(null);
    setShown(null);
    try {
      setAnswer(
        await api.post<ResearchAnswer>(`/api/runs/${runId}/research/ask`, {
          question: q,
          synthesise,
        }),
      );
    } catch (cause) {
      setError((cause as Error).message);
      setAnswer(null);
    } finally {
      setAsking(false);
    }
  }

  async function reindex() {
    setReindexing(true);
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/research/reindex`);
      load();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setReindexing(false);
    }
  }

  if (error && !status) return <ErrorNote error={error} />;
  if (!status) return <Spinner label="Checking whether research is available" />;

  if (!status.enabled) {
    return (
      <Card
        title="IPO Research is switched off on this installation"
        subtitle="An optional feature. Everything else in Prospect works unchanged either way."
      >
        <div className="space-y-3 px-4 py-4 text-sm text-slate-600">
          <p>{status.reason}</p>
          <p>
            To turn it on, set <Mono>RAG_ENABLED=true</Mono> and restart the
            API. Retrieval is lexical by default; dense retrieval is a second
            flag, <Mono>RAG_DENSE_ENABLED</Mono>, and needs an embedding
            provider that this deployment does not have.
          </p>
          <p className="text-xs text-slate-500">
            It is off by default deliberately. The appraisal — extraction,
            verification, calculation, the decision — does not use retrieval
            and must not appear to depend on it.
          </p>
        </div>
      </Card>
    );
  }

  const withheld = Object.entries(status.withheld_from_you);

  return (
    <div className="space-y-4">
      <Card
        title="What this screen will and will not answer"
        subtitle="Research supplies context and the issuer's own words. It never supplies a figure for an output."
        right={
          <Button onClick={reindex} disabled={reindexing}>
            {reindexing ? "Rebuilding\u2026" : "Rebuild index"}
          </Button>
        }
      >
        <dl className="grid grid-cols-2 divide-x divide-slate-150 border-b border-slate-150 sm:grid-cols-5">
          <Stat label="Passages indexed" value={status.index.chunks} />
          <Stat label="Documents" value={status.index.documents.length} />
          <Stat
            label="Searchable by you"
            value={status.visible_to_you}
            tone={status.visible_to_you < status.index.chunks ? "warn" : "default"}
            hint="Computed from your role before anything is scored, not after."
          />
          <Stat
            label="Retrieval"
            value={status.config.dense_enabled ? "hybrid" : "lexical"}
            tone={status.config.dense_enabled ? "default" : "warn"}
            hint={status.index.dense}
          />
          <Stat
            label="Built in"
            value={`${status.index.build_seconds.toFixed(1)}s`}
          />
        </dl>

        <div className="space-y-2 px-4 py-3 text-xs text-slate-600">
          <p>
            <span className="font-semibold text-ink">Dense half:</span>{" "}
            {status.index.dense}. Where it has not run, every result below is
            BM25 plus a deterministic reranker, and the hybrid is one half.
          </p>
          {withheld.length > 0 && (
            <p className="text-amber-800">
              <span className="font-semibold">Withheld from you:</span>{" "}
              {withheld
                .map(([reason, count]) => `${count} passage(s) — ${reason.replace(/_/g, " ")}`)
                .join("; ")}
              . They exist and were not shown, which is not the same as there
              being nothing.
            </p>
          )}
          {status.index.documents_skipped.length > 0 && (
            <p className="text-amber-800">
              <span className="font-semibold">Not indexed:</span>{" "}
              {status.index.documents_skipped
                .map((d) => `${d.file_name} (${d.reason})`)
                .join("; ")}
            </p>
          )}
          <p className="font-mono text-[10px] text-slate-400">
            {status.config.index_version}
          </p>
        </div>
      </Card>

      <Card title="Ask the documents">
        <div className="px-4 py-3">
          <div className="flex gap-2">
            <input
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && ask(question)}
              placeholder="What does the company disclose about&hellip;"
              className="flex-1 rounded border border-slate-300 px-3 py-1.5 text-sm"
            />
            <Button
              variant="primary"
              onClick={() => ask(question)}
              disabled={asking || question.trim().length < 3}
            >
              {asking ? "Searching\u2026" : "Ask"}
            </Button>
          </div>

          <label className="mt-2 flex items-center gap-2 text-xs text-slate-600">
            <input
              type="checkbox"
              checked={synthesise}
              onChange={(e) => setSynthesise(e.target.checked)}
            />
            Ask the reader to write a short answer from the passages
            <span className="text-slate-400">
              (off by default: the passages alone need no model and invent
              nothing; a written answer is checked sentence by sentence and
              anything unsupported is struck out)
            </span>
          </label>

          <div className="mt-3 flex flex-wrap gap-1.5">
            {EXAMPLES.map((example) => (
              <button
                key={example}
                onClick={() => {
                  setQuestion(example);
                  ask(example);
                }}
                className="rounded border border-slate-200 px-2 py-1 text-[11px] text-slate-600 hover:bg-slate-50"
              >
                {example}
              </button>
            ))}
          </div>
        </div>
      </Card>

      {error && <ErrorNote error={error} />}
      {asking && <Spinner label="Searching this case's documents" />}

      {answer && !asking && (
        <Answer answer={answer} onShow={setShown} shown={shown} />
      )}
    </div>
  );
}

function Answer({
  answer,
  onShow,
  shown,
}: {
  answer: ResearchAnswer;
  onShow: (citation: Citation | null) => void;
  shown: Citation | null;
}) {
  const plan = answer.retrieval?.plan;
  const abstained = answer.mode === "abstained";

  return (
    <div className="space-y-4">
      {answer.deferred_to && (
        <div className="rounded border border-amber-300 bg-amber-50 px-4 py-3">
          <p className="text-xs font-semibold text-amber-900">
            This question is answered on the{" "}
            {answer.deferred_to.screens.join(" and ")} screen
            {answer.deferred_to.screens.length > 1 ? "s" : ""}, not here.
          </p>
          <p className="mt-1 text-xs text-amber-900">{answer.deferred_to.why}</p>
          <p className="mt-1 text-[11px] text-amber-800">
            Routed to <Mono>{answer.deferred_to.route}</Mono> &mdash;{" "}
            {answer.deferred_to.where}. The passages below are context for that
            figure, not the figure.
          </p>
        </div>
      )}

      <Card
        title={abstained ? "No answer is offered" : "Answer"}
        subtitle={
          answer.mode === "synthesis"
            ? `Written by ${answer.model}, from the passages below only, then checked sentence by sentence`
            : answer.mode === "evidence"
              ? "The issuer's own words, ranked. No model was used."
              : undefined
        }
        right={
          <span
            className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
              abstained
                ? "bg-amber-100 text-amber-800"
                : "bg-slate-100 text-slate-600"
            }`}
          >
            {answer.state}
          </span>
        }
      >
        <div className="space-y-3 px-4 py-3">
          <p className="whitespace-pre-wrap text-sm text-slate-700">
            {answer.answer}
          </p>

          {answer.grounding && (
            <p className="text-xs text-slate-500">
              Grounding: {answer.grounding.supported} of{" "}
              {answer.grounding.supported + answer.grounding.unsupported}{" "}
              sentence(s) had every figure present in the evidence
              {answer.grounding.faithfulness !== null &&
                ` (${(answer.grounding.faithfulness * 100).toFixed(0)}%)`}
              .
            </p>
          )}

          {answer.removed_sentences.length > 0 && (
            <div className="rounded border border-red-200 bg-red-50 px-3 py-2">
              <p className="text-xs font-semibold text-red-800">
                {answer.removed_sentences.length} sentence(s) were removed
                before you saw them: a figure in each appears in none of the
                evidence the reader was given.
              </p>
              <ul className="mt-1 space-y-1">
                {answer.removed_sentences.map((sentence) => (
                  <li key={sentence} className="text-xs italic text-red-700 line-through">
                    {sentence}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {answer.conflicts.map((conflict) => (
            <div
              key={conflict.documents.join("|")}
              className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900"
            >
              <span className="font-semibold">
                {conflict.documents.join(" and ")}
              </span>{" "}
              {conflict.note}
            </div>
          ))}

          {answer.warnings.map((warning) => (
            <p key={warning} className="text-xs text-amber-800">
              {warning}
            </p>
          ))}

          {plan && (
            <details className="text-xs text-slate-500">
              <summary className="cursor-pointer">
                How this question was read
              </summary>
              <dl className="mt-2 space-y-1 border-l-2 border-slate-150 pl-3">
                <div>
                  <dt className="inline text-slate-400">Intent: </dt>
                  <dd className="inline">{plan.intent}</dd>
                </div>
                <div>
                  <dt className="inline text-slate-400">Route: </dt>
                  <dd className="inline">{plan.route}</dd>
                </div>
                {plan.periods.length > 0 && (
                  <div>
                    <dt className="inline text-slate-400">Periods: </dt>
                    <dd className="inline">{plan.periods.join(", ")}</dd>
                  </div>
                )}
                {plan.expansions.length > 0 && (
                  <div>
                    <dt className="inline text-slate-400">Also searched: </dt>
                    <dd className="inline">{plan.expansions.join("; ")}</dd>
                  </div>
                )}
                {plan.notes.map((note) => (
                  <p key={note} className="text-slate-500">
                    {note}
                  </p>
                ))}
                <p className="font-mono text-[10px] text-slate-400">
                  {Object.entries(answer.retrieval?.timings_ms ?? {})
                    .map(([stage, ms]) => `${stage} ${ms}ms`)
                    .join(" \u00b7 ")}
                </p>
              </dl>
            </details>
          )}
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_460px]">
        <Card
          title={`Evidence (${answer.evidence.length})`}
          subtitle="Ranked. Select a passage to see the page it is on."
        >
          {answer.evidence.length === 0 ? (
            <Empty>
              Nothing was retrieved. The documents were searched; this is not a
              statement that they are silent.
            </Empty>
          ) : (
            <ul className="divide-y divide-slate-150">
              {answer.evidence.map((item, index) => (
                <Passage
                  key={item.chunk_id}
                  item={item}
                  rank={index + 1}
                  selected={shown?.documentId === item.citation.document_id &&
                    shown?.page === item.citation.page}
                  onShow={onShow}
                />
              ))}
            </ul>
          )}
        </Card>

        <div className="rounded-lg border border-slate-200 bg-white shadow-sm lg:sticky lg:top-14 lg:h-[calc(100vh-5rem)]">
          <PageViewer citation={shown} />
        </div>
      </div>
    </div>
  );
}

function Passage({
  item,
  rank,
  selected,
  onShow,
}: {
  item: ResearchEvidence;
  rank: number;
  selected: boolean;
  onShow: (citation: Citation | null) => void;
}) {
  const c = item.citation;
  const above = c.confidentiality !== "public";
  return (
    <li>
      <button
        onClick={() =>
          onShow({
            documentId: c.document_id,
            documentName: c.file_name,
            page: c.page,
            quote: "",
            bbox: null,
          })
        }
        className={`w-full px-4 py-3 text-left hover:bg-slate-50 ${
          selected ? "bg-slate-50" : ""
        }`}
      >
        <p className="flex flex-wrap items-baseline gap-2">
          <span className="font-mono text-[10px] text-slate-400">{rank}</span>
          <span className="text-xs font-medium text-ink">{c.file_name}</span>
          <span className="text-[11px] text-slate-500">page {c.page}</span>
          {c.section && (
            <span className="text-[11px] text-slate-400">{c.section}</span>
          )}
          {above && (
            <span className="rounded bg-amber-100 px-1 text-[10px] text-amber-800">
              {c.confidentiality} — not sent to any model
            </span>
          )}
          {c.table_id && (
            <span className="rounded bg-slate-100 px-1 text-[10px] text-slate-600">
              table{c.row_label ? `: ${c.row_label}` : ""}
            </span>
          )}
          {c.is_scanned && (
            <span className="rounded bg-amber-100 px-1 text-[10px] text-amber-800">
              scanned
              {c.ocr_confidence !== null &&
                ` ${(c.ocr_confidence * 100).toFixed(0)}%`}
            </span>
          )}
        </p>
        <p className="mt-1.5 line-clamp-6 whitespace-pre-wrap text-xs text-slate-600">
          {item.text}
        </p>
        <p className="mt-1 font-mono text-[10px] text-slate-400">
          {Object.entries(item.ranks)
            .map(([retriever, position]) => `${retriever} #${position}`)
            .join(" \u00b7 ")}
        </p>
      </button>
    </li>
  );
}
