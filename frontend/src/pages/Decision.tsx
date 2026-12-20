/**
 * Screen 6 - decision support.
 *
 * Five questions a committee asks that the metrics do not answer by
 * themselves: what was public on the day, how much may we bid, what should we
 * ask, is that other figure wrong or only defined differently, and what can
 * be sold when. None of it recommends anything.
 */

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api } from "../lib/api";
import { useCanReview } from "../lib/session";
import type {
  Capacity,
  GroupNote,
  Explained,
  PointInTime,
  RiskFlag,
  Timeline,
} from "../lib/types";
import { Button, Card, Empty, ErrorNote, Spinner } from "../components/primitives";

const input = "rounded border border-slate-300 px-2 py-1 text-xs";

/** How a figure was arrived at, in words a reader does not have to decode. */
const BASIS: Record<string, string> = {
  published: "published figures",
  lower_bound_from_published: "a conservative bound on published figures",
  simulated: "SIMULATED figures",
  not_published: "a figure nobody has published",
  unstated: "figures of unstated origin",
};

const basis = (key: string) => BASIS[key] ?? key.replace(/_/g, " ");

/** Load on mount and on demand, keeping the error beside the panel it broke. */
function useLoad<T>(path: string) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    setError("");
    api.get<T>(path).then(setData).catch((c) => setError((c as Error).message));
  }, [path]);
  useEffect(load, [load]);
  return { data, setData, error, setError };
}

function Panel({
  title,
  subtitle,
  error,
  waiting,
  right,
  children,
}: {
  title: string;
  subtitle: string;
  error: string;
  waiting: boolean;
  right?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card title={title} subtitle={subtitle} right={right}>
      {error && (
        <div className="p-4">
          <ErrorNote error={error} />
        </div>
      )}
      {waiting && !error ? <Spinner /> : children}
    </Card>
  );
}

export function Decision({ runId, onChange }: { runId: string; onChange: () => void }) {
  return (
    <div className="space-y-4">
      <Dates runId={runId} onChange={onChange} />
      <Exposure runId={runId} />
      <Risks runId={runId} />
      <Explain runId={runId} />
      <Lifecycle runId={runId} />
    </div>
  );
}

// ------------------------------------------------------------ point in time

function Dates({ runId, onChange }: { runId: string; onChange: () => void }) {
  const [from, setFrom] = useState("2026-10-15");
  const [to, setTo] = useState("2026-11-30");
  const { data, error, setError } = useLoad<PointInTime>(
    `/api/runs/${runId}/point-in-time?dates=${from},${to}`,
  );
  const canReview = useCanReview();
  const [date, setDate] = useState("");
  const [why, setWhy] = useState("");

  async function fix() {
    try {
      await api.put(`/api/runs/${runId}/decision-date`, {
        decision_date: date || null,
        rationale: why,
      });
      setWhy("");
      onChange();
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  const change = data?.changes[0];
  return (
    <Panel
      title="What was public, and when"
      subtitle="The same case on two dates. A document published after the date, or with no known date, is not used."
      error={error}
      waiting={!data}
      right={
        <span className="flex items-center gap-1 text-[11px] text-slate-500">
          <input type="date" aria-label="First date" value={from} className={input}
            onChange={(e) => e.target.value && setFrom(e.target.value)} />
          and
          <input type="date" aria-label="Second date" value={to} className={input}
            onChange={(e) => e.target.value && setTo(e.target.value)} />
        </span>
      }
    >
      {data && (
        <>
          <div className="grid divide-x divide-slate-150 sm:grid-cols-2">
            {data.views.map((view) => (
              <div key={view.as_of} className="px-4 py-3 text-xs">
                <p className="font-semibold text-ink">
                  {view.as_of}
                  {view.as_of === data.decision_date && (
                    <span className="ml-2 font-normal text-calculated">decision date</span>
                  )}
                </p>
                <p className="mt-1 text-slate-600">
                  {view.facts} facts, {view.metrics_computed} metrics
                </p>
                <p className="mt-2 text-[11px] text-slate-500">Left out:</p>
                <ul className="text-[11px] text-slate-600">
                  {view.documents.filter((d) => !d.used).map((d) => (
                    <li key={d.file_name}>
                      {d.file_name}:{" "}
                      {d.published_on ? `published ${d.published_on}` : "publication date unknown"}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
          {change && (
            <p className="border-t border-slate-150 px-4 py-2 text-[11px] text-slate-600">
              Known only by {change.to}:{" "}
              {Object.keys(change.added).length === 0 && Object.keys(change.changed).length === 0
                ? "nothing new."
                : [
                    ...Object.entries(change.added).map(([k, v]) => `${k} = ${v}`),
                    ...Object.entries(change.changed).map(
                      ([k, [a, b]]) => `${k} changed from ${a} to ${b}`,
                    ),
                  ].join("; ")}
            </p>
          )}
          {canReview && (
            <div className="flex flex-wrap items-center gap-2 border-t border-slate-150 px-4 py-2 text-[11px]">
              Decision date
              <input type="date" aria-label="Decision date" value={date} className={input}
                onChange={(e) => setDate(e.target.value)} />
              <input value={why} placeholder="Why this date" className={`${input} flex-1`}
                onChange={(e) => setWhy(e.target.value)} />
              <Button onClick={fix} disabled={!date || why.trim().length < 3}>
                Set date
              </Button>
            </div>
          )}
        </>
      )}
    </Panel>
  );
}

// ---------------------------------------------------------------- exposure

const crore = (v: string | null) =>
  v === null
    ? "—"
    : `₹${Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 })} Cr`;

/** Who the group cap is about. Naming them is what a document can settle. */
function Group({ runId }: { runId: string }) {
  const { data, error } = useLoad<GroupNote>(`/api/runs/${runId}/entities`);
  if (error || !data) return null;
  return (
    <div className="border-t border-slate-150 px-4 py-2 text-[11px]">
      <p className="text-slate-600">
        <span className="font-medium">The group, by name:</span>{" "}
        {data.entities.map((e) => `${e.name} (${e.role}, p.${e.page ?? "—"})`).join("; ")}
        {data.group_companies.page ? (
          <> Group companies are listed at p.{data.group_companies.page}.</>
        ) : null}
      </p>
      <p className="mt-1 text-assumed">
        Missing: {data.what_is_missing}. So {data.so_the_check}.
      </p>
    </div>
  );
}

function Exposure({ runId }: { runId: string }) {
  const [bid, setBid] = useState("40");
  const [asked, setAsked] = useState("40");
  const { data, error } = useLoad<Capacity>(
    `/api/runs/${runId}/exposure-capacity?bid_cr=${encodeURIComponent(asked)}`,
  );
  const limit = data?.limits.find((l) => l.id === data.binding);
  return (
    <Panel
      title="How much the bank may bid"
      subtitle="The bid is tested against every limit, RBI and internal, as if it were allotted in full."
      error={error}
      waiting={!data}
      right={
        <span className="flex items-center gap-2 text-[11px] text-slate-500">
          Bid, ₹ crore
          <input value={bid} inputMode="decimal" aria-label="Bid in crore"
            onChange={(e) => setBid(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && setAsked(bid)}
            className={`${input} w-24 text-right`} />
          <Button onClick={() => setAsked(bid)} disabled={!bid.trim()}>Test</Button>
        </span>
      }
    >
      {data && (
        <>
          {data.simulated && (
            <p className="bg-amber-50 px-4 py-2 text-[11px] text-amber-900">
              <strong>Partly simulated.</strong> {data.position_label || "The bank position"}
              {data.position_as_of && ` (as at ${data.position_as_of})`}. What the bank has
              already put into the capital market is not public and is invented here; the
              capital it is measured against is published and cited below. Do not use this
              result for a real bid.
            </p>
          )}
          <p className={`px-4 py-3 text-sm font-semibold ${
            data.breaches.length ? "text-refused" : data.untested.length ? "text-assumed" : "text-calculated"}`}>
            {data.breaches.length
              ? `${crore(data.bid_cr)} would breach: ${data.breaches.join(", ")}`
              : data.untested.length
                ? `No breach found, but not every limit could be tested: ${data.untested.join(", ")}`
                : `${crore(data.bid_cr)} is inside every limit`}
          </p>
          {data.maximum_bid && limit && (
            <p className="px-4 pb-3 text-[11px] text-slate-600">
              The largest bid allowed is {data.maximum_bid.lots} lots (
              {Number(data.maximum_bid.shares).toLocaleString("en-IN")} shares,{" "}
              {crore(data.maximum_bid.value_cr)}), set by: {limit.name}.
            </p>
          )}
          <div className="overflow-x-auto border-t border-slate-150">
            <table className="w-full text-left text-xs">
              <thead className="text-[11px] text-slate-500">
                <tr>
                  <th className="px-4 py-2 font-medium">Limit</th>
                  <th className="px-4 py-2 text-right font-medium">Ceiling</th>
                  <th className="px-4 py-2 text-right font-medium">Used now</th>
                  <th className="px-4 py-2 text-right font-medium">After bid</th>
                  <th className="px-4 py-2 font-medium">Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {data.limits.map((l) => (
                  <tr key={l.id}>
                    <td className="px-4 py-2">
                      <span className="text-ink">{l.name}</span>
                      <span className="block text-[11px] text-slate-500">
                        {l.kind === "regulatory"
                          ? `RBI${l.clause ? ` ${l.clause}` : ""}`
                          : "Bank policy"}{" "}
                        &middot; {l.formula}
                        {l.bases.length > 0 && ` · from ${l.bases.map(basis).join(" + ")}`}
                      </span>
                      {l.why_not_tested && (
                        <span className="block text-[11px] text-assumed">
                          {l.why_not_tested}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-2 text-right">{crore(l.ceiling)}</td>
                    <td className="px-4 py-2 text-right">{crore(l.used)}</td>
                    <td className="px-4 py-2 text-right">{crore(l.after)}</td>
                    <td className={`px-4 py-2 ${l.status === "breach" ? "text-refused" : l.status === "within" ? "text-calculated" : "text-assumed"}`}>
                      {l.status}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="border-t border-slate-150 px-4 py-2 text-[11px]">
            {data.regulation_confirmed ? (
              <p className="text-slate-600">
                <span className="text-calculated">Checked against the circular</span>
                {data.confirmed_on && ` on ${data.confirmed_on}`}: {data.citation.title},{" "}
                {data.citation.reference}
                {data.citation.dated && ` (${data.citation.dated})`}
                {data.citation.paragraphs && `, ${data.citation.paragraphs}`}.{" "}
                {data.base_rule && `The base is ${data.base_rule}`}
              </p>
            ) : (
              <p className="text-assumed">
                The RBI percentages have not been checked against the RBI text itself.
                Compliance must confirm them before use.
              </p>
            )}
            {Object.entries(data.position_provenance ?? {})
              .filter(([, p]) => p.working)
              .map(([key, p]) => (
                <p key={key} className="mt-1 text-slate-500">
                  <span className="font-mono">{key}</span>: {p.working}
                </p>
              ))}
          </div>
          <Group runId={runId} />
        </>
      )}
    </Panel>
  );
}

// -------------------------------------------------------------------- risk

function Risks({ runId }: { runId: string }) {
  const { data, error } = useLoad<{ flags: RiskFlag[]; note: string }>(
    `/api/runs/${runId}/risk-flags`,
  );
  return (
    <Panel
      title="Questions for the analyst"
      subtitle={data?.note ?? "Where the verified figures deserve a closer look."}
      error={error}
      waiting={!data}
    >
      {data && (
        <ul className="divide-y divide-slate-100">
          {data.flags.map((f) => (
            <li key={f.key} className="px-4 py-3 text-xs">
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-medium text-ink">{f.title}</span>
                <span className={f.status === "raised" ? "text-assumed" : f.status === "clear" ? "text-calculated" : "text-slate-500"}>
                  {f.status === "raised" ? `raised, ${f.attention}` : f.status.replace("_", " ")}
                </span>
              </div>
              <p className="mt-1 text-slate-600">{f.finding}</p>
              {f.threshold && f.status === "not_assessed" && (
                <p className="mt-0.5 text-[11px] text-slate-500">{f.threshold}</p>
              )}
              {f.status === "raised" && (
                <ul className="mt-1 list-disc pl-5 text-slate-700">
                  {f.questions.map((q) => <li key={q}>{q}</li>)}
                </ul>
              )}
              {f.inputs.length > 0 && (
                <p className="mt-1 text-[11px] text-slate-500">
                  {f.formula}. From{" "}
                  {f.inputs.map((i) => `${i.label} ${i.value} (p.${i.page ?? "—"})`).join(", ")}
                </p>
              )}
              {f.caveat && <p className="mt-1 text-[11px] text-slate-500">{f.caveat}</p>}
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

// ------------------------------------------------------------- definitions

function Explain({ runId }: { runId: string }) {
  const [value, setValue] = useState("852.09");
  const [asked, setAsked] = useState("852.09");
  const { data, error } = useLoad<Explained>(
    `/api/runs/${runId}/explain-figure?value=${encodeURIComponent(asked)}`,
  );
  return (
    <Panel
      title="Wrong, or a different definition?"
      subtitle="Enter an offer size quoted elsewhere, in ₹ crore, to see which definition it matches."
      error={error}
      waiting={!data}
      right={
        <span className="flex gap-2">
          <input value={value} inputMode="decimal" aria-label="Offer size in crore"
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && setAsked(value)}
            className={`${input} w-28 text-right`} />
          <Button onClick={() => setAsked(value)} disabled={!value.trim()}>Explain</Button>
        </span>
      }
    >
      {data && (
        <div className="px-4 py-3 text-xs">
          <p className={data.kind === "contradiction" ? "text-refused" : "text-ink"}>
            {data.detail}
          </p>
          <ul className="mt-2 space-y-1 text-[11px] text-slate-600">
            {data.definitions.map((d) => (
              <li key={d.key}>
                <span className="font-mono text-ink">{Number(d.value).toFixed(2)}</span>{" "}
                {d.label} ({d.formula})
              </li>
            ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

// --------------------------------------------------------------- lifecycle

const FIELDS = [
  ["allotment_date", "Allotment date", "date"],
  ["listing_date", "Listing date", "date"],
  ["shares_allotted", "Shares allotted", "text"],
  ["acquisition_price", "Price paid, ₹", "text"],
] as const;

function Lifecycle({ runId }: { runId: string }) {
  const { data, setData, error, setError } = useLoad<Timeline>(
    `/api/runs/${runId}/lifecycle`,
  );
  const canReview = useCanReview();
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [why, setWhy] = useState("");
  const [price, setPrice] = useState("");

  async function save() {
    try {
      setData(
        await api.put<Timeline>(`/api/runs/${runId}/lifecycle`, {
          milestones: { ...data?.milestones, ...draft },
          rationale: why,
        }),
      );
      setDraft({});
      setWhy("");
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  async function test() {
    try {
      setData(await api.get<Timeline>(
        `/api/runs/${runId}/lifecycle?price=${encodeURIComponent(price)}`));
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  return (
    <Panel
      title="After allotment"
      subtitle={data?.note ?? "Dates, lock-in and the stop-loss level."}
      error={error}
      waiting={!data}
    >
      {data && (
        <div className="grid gap-4 px-4 py-3 text-xs md:grid-cols-2">
          <div>
            <ol className="space-y-1.5">
              {data.events.map((e) => (
                <li key={e.label} className="flex gap-3">
                  <span className="w-24 shrink-0 font-mono text-slate-500">
                    {e.date ?? "not set"}
                  </span>
                  <span>
                    <span className="text-ink">{e.label}</span>
                    <span className="block text-[11px] text-slate-500">{e.source}</span>
                  </span>
                </li>
              ))}
            </ol>
          </div>
          <div className="space-y-2">
            {data.tranches.map((t) => (
              <p key={t.free_on} className={t.locked ? "text-assumed" : "text-calculated"}>
                {Number(t.share_pct)}% of shares
                {t.shares && ` (${Number(t.shares).toLocaleString("en-IN")})`}:{" "}
                {t.locked ? `locked for ${t.days_left} more days` : `free since ${t.free_on}`}
              </p>
            ))}
            <p className="text-slate-600">
              Stop-loss level {data.stop_loss_price ? `₹${data.stop_loss_price}` : "not set"}
              {data.price_is_assumed && ", using the cap price until the price paid is entered"}.
            </p>
            <p className="flex items-center gap-2">
              <input value={price} placeholder="Market price, ₹" aria-label="Market price"
                onChange={(e) => setPrice(e.target.value)} className={`${input} w-32`} />
              <Button onClick={test} disabled={!price.trim()}>Check price</Button>
            </p>
            {data.alert && (
              <p className={data.alert.triggered ? "text-refused" : "text-calculated"}>
                {data.alert.message ??
                  (data.alert.triggered ? "The stop-loss level is reached." : "Above the stop-loss level.")}
              </p>
            )}
          </div>
          {canReview && (
            <div className="flex flex-wrap items-end gap-2 border-t border-slate-150 pt-3 md:col-span-2">
              {FIELDS.map(([key, label, type]) => (
                <label key={key} className="text-[11px] text-slate-500">
                  {label}
                  <input type={type} value={draft[key] ?? data.milestones[key] ?? ""}
                    onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
                    className={`${input} mt-0.5 block w-36`} />
                </label>
              ))}
              <input value={why} placeholder="Where these were read"
                onChange={(e) => setWhy(e.target.value)} className={`${input} flex-1`} />
              <Button onClick={save}
                disabled={!Object.keys(draft).length || why.trim().length < 3}>
                Record
              </Button>
            </div>
          )}
        </div>
      )}
      {data?.events.length === 0 && <Empty>No dates are known yet.</Empty>}
    </Panel>
  );
}
