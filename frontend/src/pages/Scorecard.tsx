/**
 * Screen 8 - what the run claims about itself, and the evidence for it.
 *
 * A self-reported accuracy figure is worth nothing on its own, so no number
 * on this screen is shown without three things beside it: the method, in a
 * sentence; the denominator it was counted over; and whatever qualifies it.
 * A criterion the system cannot measure says so rather than showing a zero
 * or a hundred.
 *
 * The lower half is the gold set, field by field. That is the part a
 * sceptical reader actually needs: the percentage above is only as good as
 * the rows it was computed from, and every row names the person who read
 * it, the document, the page and the sentence.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import type { Evaluation, GoldOutcome, GoldRow, GoldSetBody, Measure, ScorecardBody } from "../lib/types";
import { Card, Empty, ErrorNote, Mono, Spinner } from "../components/primitives";

export function Scorecard({ runId }: { runId: string }) {
  const [card, setCard] = useState<ScorecardBody | null>(null);
  const [gold, setGold] = useState<GoldSetBody | null>(null);
  const [evaluation, setEvaluation] = useState<Evaluation | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .get<ScorecardBody>(`/api/runs/${runId}/scorecard`)
      .then(setCard)
      .catch((cause) => setError((cause as Error).message));
    api
      .get<GoldSetBody>(`/api/runs/${runId}/gold-set`)
      .then(setGold)
      .catch(() => undefined);
    api
      .get<Evaluation>(`/api/runs/${runId}/evaluation`)
      .then(setEvaluation)
      .catch(() => undefined);
  }, [runId]);

  useEffect(load, [load]);

  return (
    <div className="space-y-4">
      {error && <ErrorNote error={error} />}

      <Card
        title="Evaluation scorecard"
        subtitle={
          card
            ? `${card.meeting_target} of ${card.measured} measurable criteria are at or above target. ${
                card.total - card.measured
              } cannot be measured from inside the system and say so.`
            : undefined
        }
        right={
          card && (
            <dl className="text-right text-[10px] leading-tight text-slate-500">
              <div>
                <dt className="inline text-slate-400">gold set </dt>
                <dd className="inline font-mono">{card.gold_digest || "—"}</dd>
              </div>
              <div>
                <dt className="inline text-slate-400">policy </dt>
                <dd className="inline font-mono">{card.policy_hash || "—"}</dd>
              </div>
            </dl>
          )
        }
      >
        {card === null ? (
          <Spinner label="Measuring" />
        ) : (
          <ul className="divide-y divide-slate-100">
            {card.measures.map((measure) => (
              <MeasureRow key={measure.key} measure={measure} />
            ))}
          </ul>
        )}
      </Card>

      {evaluation && <Measured result={evaluation} />}
      {gold && <GoldSet gold={gold} />}
    </div>
  );
}

/** What the live model got right, and what the gate did with the rest. */
function Measured({ result }: { result: Evaluation }) {
  const { gate, live } = result;
  if (!result.measured || !gate)
    return (
      <Card title="Measured accuracy">
        <Empty>{result.note}</Empty>
      </Card>
    );
  return (
    <Card
      title="Measured accuracy"
      subtitle={`Measured ${result.measured_at}, on one issuer. It says nothing yet about other prospectuses.`}
    >
      <ul className="space-y-1 px-4 py-3 text-xs text-slate-700">
        <li>
          Checking alone: {gate.wrong_figures_accepted} of {gate.wrong_figures_offered} wrong
          neighbouring figures were accepted, and {gate.annotations_passed} hand-read figures
          passed.
        </li>
        {result.routing?.overall?.fields ? (
          <li>
            Routing, measured without a model: the page holding the answer is among
            the six shown for{" "}
            {(result.routing.overall["hit@6"] * 100).toFixed(0)}% of{" "}
            {result.routing.overall.fields} annotated fields, and ranked first for{" "}
            {(result.routing.overall["hit@1"] * 100).toFixed(0)}% (MRR{" "}
            {result.routing.overall.mrr.toFixed(2)}).
          </li>
        ) : null}
        {live ? (
          <>
            <li>
              Live model: {live.correct} of {live.fields} fields read correctly and accepted (
              {live.coverage_pct}%). Answered by{" "}
              {Object.entries(live.answered_by ?? { [live.model]: live.fields })
                .map(([name, count]) => `${name} (${count})`)
                .join(", ")}
              .
            </li>
            {(live.fell_back ?? []).map((note) => (
              <li key={note} className="text-assumed">
                {note}
              </li>
            ))}
            <li className={live.wrong_accepted ? "text-refused" : "text-calculated"}>
              Wrong values accepted: {live.wrong_accepted}. Wrong values refused:{" "}
              {live.wrong_refused}.
            </li>
            <li>
              Right values refused: {live.right_refused}. Not found: {live.not_found}.
              {live.not_run > 0 && ` Not run: ${live.not_run}.`}
            </li>
          </>
        ) : (
          <li className="text-assumed">The live model has not been measured on this machine.</li>
        )}
      </ul>
      {live?.where_it_was_lost && (
        <div className="border-t border-slate-150 px-4 py-3">
          <p className="text-[11px] font-semibold text-ink">Where each reading was lost</p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            A router miss and a refusal by the cell proof need completely different
            work, so they are counted apart rather than together as &ldquo;failures&rdquo;.
          </p>
          <ul className="mt-2 space-y-1 text-[11px]">
            {Object.entries(live.where_it_was_lost.counts).map(([stage, count]) => (
              <li key={stage} className="flex gap-3">
                <span className="w-40 shrink-0 font-mono text-slate-600">{stage}</span>
                <span className="w-8 shrink-0 text-right tabular-nums font-semibold">
                  {count}
                </span>
                <span className="text-slate-600">
                  {live.where_it_was_lost.advice[stage] ?? "cleared every check"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {live && (
        <details className="border-t border-slate-150 px-4 py-2 text-[11px]">
          <summary className="cursor-pointer text-slate-600">Every field</summary>
          <table className="mt-2 w-full text-left">
            <tbody className="divide-y divide-slate-100">
              {live.rows.map((r) => (
                <tr key={r.key}>
                  <td className="py-1 pr-3 font-mono">{r.key}</td>
                  <td className="py-1 pr-3 text-slate-500">{r.model ?? "—"}</td>
                  <td className="py-1 pr-3">{r.outcome.replace("_", " ")}</td>
                  <td className="py-1 pr-3 font-mono text-slate-500">{r.stage}</td>
                  <td className="py-1 pr-3">read {r.read ?? "nothing"}</td>
                  <td className="py-1">expected {r.expected}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </Card>
  );
}

/** A full bar, a partial bar and the shortfall, so the gap is visible. */
function Bar({ pct, tone }: { pct: number; tone: string }) {
  return (
    <div
      className="h-1.5 w-full overflow-hidden rounded-full bg-slate-150"
      role="presentation"
    >
      <div
        className={`h-full rounded-full ${tone}`}
        style={{ width: `${Math.max(0, Math.min(100, pct))}%` }}
      />
    </div>
  );
}

function MeasureRow({ measure }: { measure: Measure }) {
  const [open, setOpen] = useState(false);
  const pct = measure.value === null ? null : Number(measure.value);

  const tone =
    measure.meets_target === null
      ? { text: "text-slate-500", bar: "bg-slate-300", chip: "bg-slate-100 text-slate-600 ring-slate-200" }
      : measure.meets_target
        ? { text: "text-calculated", bar: "bg-emerald-500", chip: "bg-emerald-50 text-emerald-800 ring-emerald-200" }
        : { text: "text-assumed", bar: "bg-amber-500", chip: "bg-amber-50 text-amber-800 ring-amber-200" };

  return (
    <li className="px-4 py-3.5">
      <div className="flex items-start gap-4">
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <h3 className="text-xs font-semibold text-ink">{measure.title}</h3>
            {measure.target && (
              <span
                className={`rounded px-1.5 py-0.5 text-[10px] font-medium ring-1 ring-inset ${tone.chip}`}
              >
                target {measure.target}%
              </span>
            )}
          </div>
          <p className="mt-1 max-w-3xl text-[11px] leading-relaxed text-slate-600">
            {measure.method}
          </p>
        </div>

        <div className="w-44 shrink-0 text-right">
          <p className={`text-2xl font-semibold tabular-nums ${tone.text}`}>
            {pct === null ? (
              <span className="text-sm font-medium">not measured</span>
            ) : (
              <>
                {measure.value}
                <span className="text-sm font-normal text-slate-400">%</span>
              </>
            )}
          </p>
          <p className="mt-0.5 text-[10px] tabular-nums text-slate-500">
            {measure.denominator > 0
              ? `${measure.numerator} of ${measure.denominator} ${measure.basis}`
              : measure.basis}
          </p>
          {pct !== null && (
            <div className="mt-1.5">
              <Bar pct={pct} tone={tone.bar} />
            </div>
          )}
        </div>
      </div>

      {measure.caveats.length > 0 && (
        <ul className="mt-2 space-y-1">
          {measure.caveats.map((caveat, index) => (
            <li
              key={index}
              className="flex gap-2 rounded bg-slate-50 px-2 py-1.5 text-[11px] leading-relaxed text-slate-600"
            >
              <span aria-hidden className="text-slate-400">
                &middot;
              </span>
              <span>{caveat}</span>
            </li>
          ))}
        </ul>
      )}

      {Object.keys(measure.detail).length > 0 && (
        <div className="mt-2">
          <button
            type="button"
            onClick={() => setOpen(!open)}
            className="text-[11px] text-slate-500 underline-offset-2 hover:text-ink hover:underline"
          >
            {open ? "Hide" : "Show"} the figures behind this
          </button>
          {open && (
            <dl className="mt-1.5 grid gap-x-6 gap-y-1 rounded border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] sm:grid-cols-2">
              {Object.entries(measure.detail).map(([key, value]) => (
                <div key={key} className="flex justify-between gap-3">
                  <dt className="text-slate-500">{key.replace(/_/g, " ")}</dt>
                  <dd className="truncate text-right font-mono text-slate-700">
                    {typeof value === "object"
                      ? JSON.stringify(value)
                      : String(value)}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      )}
    </li>
  );
}

const OUTCOMES: Record<
  GoldOutcome,
  { label: string; className: string; title: string }
> = {
  agree: {
    label: "agrees",
    className: "bg-emerald-50 text-emerald-800 ring-emerald-200",
    title: "The system read what the annotator read.",
  },
  absent_both: {
    label: "absent in both",
    className: "bg-slate-100 text-slate-600 ring-slate-200",
    title:
      "The document does not state this, and the system did not claim it did.",
  },
  disagree: {
    label: "disagrees",
    className: "bg-red-50 text-red-800 ring-red-200",
    title: "Two different figures for one field. One of them is wrong.",
  },
  missed: {
    label: "missed",
    className: "bg-amber-50 text-amber-800 ring-amber-200",
    title:
      "A person found this on the page and the system did not. Counted against accuracy.",
  },
  invented: {
    label: "invented",
    className: "bg-red-50 text-red-800 ring-red-200",
    title:
      "The system reported a figure where the annotator recorded the document as silent.",
  },
  unannotated: {
    label: "not scored",
    className: "bg-slate-100 text-slate-500 ring-slate-200",
    title: "No annotation covers this field, so it is scored neither way.",
  },
};

const ORDER: GoldOutcome[] = [
  "disagree",
  "invented",
  "missed",
  "agree",
  "absent_both",
  "unannotated",
];

function GoldSet({ gold }: { gold: GoldSetBody }) {
  const [filter, setFilter] = useState<GoldOutcome | "all">("all");

  const counts = useMemo(() => {
    const out = {} as Record<GoldOutcome, number>;
    for (const row of gold.rows) out[row.outcome] = (out[row.outcome] ?? 0) + 1;
    return out;
  }, [gold.rows]);

  const rows = useMemo(() => {
    const picked =
      filter === "all" ? gold.rows : gold.rows.filter((r) => r.outcome === filter);
    return [...picked].sort(
      (a, b) => ORDER.indexOf(a.outcome) - ORDER.indexOf(b.outcome),
    );
  }, [gold.rows, filter]);

  return (
    <Card
      title="Against the hand annotations"
      subtitle={`Gold set ${gold.version}, read by hand on ${gold.annotated_on} and put through the same verification gate as the model's readings. A hand annotation gets no privilege for being human.`}
      right={
        <Mono>{gold.gold_digest}</Mono>
      }
    >
      <div className="flex flex-wrap gap-1.5 border-b border-slate-100 px-4 py-2.5">
        <FilterChip
          label={`all ${gold.rows.length}`}
          active={filter === "all"}
          onClick={() => setFilter("all")}
        />
        {ORDER.filter((outcome) => counts[outcome]).map((outcome) => (
          <FilterChip
            key={outcome}
            label={`${OUTCOMES[outcome].label} ${counts[outcome]}`}
            title={OUTCOMES[outcome].title}
            active={filter === outcome}
            onClick={() => setFilter(outcome)}
          />
        ))}
      </div>

      {rows.length === 0 ? (
        <Empty>No field in this run has that outcome.</Empty>
      ) : (
        <ul className="divide-y divide-slate-100">
          {rows.map((row) => (
            <GoldRowItem key={row.key} row={row} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function FilterChip({
  label,
  title,
  active,
  onClick,
}: {
  label: string;
  title?: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      title={title}
      onClick={onClick}
      className={`rounded px-2 py-0.5 text-[11px] font-medium transition ${
        active
          ? "bg-ink text-white"
          : "bg-slate-100 text-slate-600 hover:bg-slate-200"
      }`}
    >
      {label}
    </button>
  );
}

function GoldRowItem({ row }: { row: GoldRow }) {
  const spec = OUTCOMES[row.outcome];
  const differs = row.outcome === "disagree" || row.outcome === "invented";

  return (
    <li className="px-4 py-2.5">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="font-mono text-[11px] text-slate-700">{row.key}</span>
        <span
          title={spec.title}
          className={`inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-medium ring-1 ring-inset ${spec.className}`}
        >
          {spec.label}
        </span>
        {row.page !== null && (
          <span className="text-[11px] text-slate-500">
            {row.document || "source"} &middot; printed p.{row.page}
          </span>
        )}
        {row.annotator && (
          <span className="text-[10px] text-slate-400">read by {row.annotator}</span>
        )}
      </div>

      {(row.expected !== null || row.found !== null) && (
        <dl className="mt-1.5 flex flex-wrap gap-x-8 gap-y-1 text-[11px]">
          <div>
            <dt className="inline text-slate-400">annotated </dt>
            <dd className="inline tabular-nums text-slate-700">
              {row.expected ?? "nothing stated"}
            </dd>
          </div>
          <div>
            <dt className="inline text-slate-400">system read </dt>
            <dd
              className={`inline tabular-nums ${
                differs ? "font-semibold text-refused" : "text-slate-700"
              }`}
            >
              {row.found ?? "nothing"}
            </dd>
          </div>
        </dl>
      )}

      {row.quote && (
        <blockquote className="mt-1.5 border-l-2 border-slate-200 pl-2 text-[11px] italic leading-relaxed text-slate-600">
          &ldquo;{row.quote}&rdquo;
        </blockquote>
      )}

      {row.note && (
        <p className="mt-1.5 text-[11px] leading-relaxed text-slate-500">
          {row.note}
        </p>
      )}

      {row.detail && row.outcome !== "agree" && row.outcome !== "absent_both" && (
        <p className="mt-1.5 text-[11px] leading-relaxed text-slate-600">
          {row.detail}
        </p>
      )}
    </li>
  );
}
