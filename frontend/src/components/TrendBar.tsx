/**
 * TrendBar: the verified financial series of one run, as bars over time.
 *
 * Pure SVG. One <svg> per series: revenue, EBITDA, PAT, cashflow. Only
 * verified figures are drawn. A period the pipeline withheld is drawn as
 * an outlined slot, not as a zero, because the chart must not say a thing
 * the pipeline refused to say.
 */

import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { Card, Empty, Spinner } from "./primitives";

type Point = {
  period: string;
  value: number | null;
  field_key: string;
  status: string;
};
type Series = {
  key: string;
  label: string;
  unit: string | null;
  mixed_units: boolean;
  points: Point[];
};
type Trends = { series: Series[] };

const UNIT_LABEL: Record<string, string> = {
  INR_CR: "₹ Cr",
  INR_MN: "₹ Mn",
  INR_LAKH: "₹ Lakh",
  USD_MN: "$ Mn",
  PERCENT: "%",
};

function fmt(value: number | null): string {
  if (value === null) return "";
  const abs = Math.abs(value);
  if (abs >= 1000) return value.toFixed(0);
  if (abs >= 10) return value.toFixed(1);
  return value.toFixed(2);
}

function SeriesChart({
  series,
  onPoint,
}: {
  series: Series;
  onPoint: (fieldKey: string) => void;
}) {
  const w = 480;
  const h = 180;
  const padL = 36;
  const padR = 12;
  const padT = 16;
  const padB = 28;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;
  const n = series.points.length;
  const slot = innerW / n;
  const gap = Math.min(10, slot * 0.2);
  const barW = slot - gap;

  const values = series.points
    .map((p) => p.value)
    .filter((v): v is number => v !== null);
  const max = values.length ? Math.max(...values, 0) : 0;
  const min = values.length ? Math.min(...values, 0) : 0;
  const span = max - min || 1;
  const zeroY = padT + (max / span) * innerH;

  function y(v: number): number {
    return padT + ((max - v) / span) * innerH;
  }

  const unit =
    series.unit && UNIT_LABEL[series.unit]
      ? UNIT_LABEL[series.unit]
      : series.unit ?? "";

  return (
    <div className="px-4 py-3">
      <div className="flex items-baseline justify-between">
        <h4 className="text-xs font-semibold text-ink">{series.label}</h4>
        <span className="text-[10px] uppercase tracking-wide text-granite">
          {series.mixed_units ? "mixed units — not shown" : unit}
        </span>
      </div>
      {series.mixed_units ? (
        <p className="pt-3 text-[11px] text-refused">
          This series is stored in more than one unit. Normalise them first.
        </p>
      ) : (
        <svg
          viewBox={`0 0 ${w} ${h}`}
          className="mt-2 w-full"
          role="img"
          aria-label={`${series.label} by period`}
        >
          <line
            x1={padL}
            x2={w - padR}
            y1={zeroY}
            y2={zeroY}
            className="stroke-ink-15"
            strokeWidth={0.75}
          />
          {series.points.map((p, i) => {
            const cx = padL + i * slot + slot / 2;
            const bx = cx - barW / 2;
            if (p.value === null) {
              return (
                <g key={p.field_key} onClick={() => onPoint(p.field_key)}>
                  <rect
                    x={bx}
                    y={padT}
                    width={barW}
                    height={innerH}
                    className="cursor-pointer fill-transparent stroke-refused"
                    strokeWidth={1}
                    strokeDasharray="3 3"
                  />
                  <text
                    x={cx}
                    y={padT + innerH / 2}
                    textAnchor="middle"
                    className="pointer-events-none fill-refused text-[9px]"
                  >
                    refused
                  </text>
                  <text
                    x={cx}
                    y={h - 10}
                    textAnchor="middle"
                    className="pointer-events-none fill-granite text-[10px]"
                  >
                    {p.period}
                  </text>
                </g>
              );
            }
            const top = y(Math.max(p.value, 0));
            const bottom = y(Math.min(p.value, 0));
            return (
              <g key={p.field_key} onClick={() => onPoint(p.field_key)}>
                <title>
                  {p.period}: {fmt(p.value)} {unit} ({p.field_key})
                </title>
                <rect
                  x={bx}
                  y={top}
                  width={barW}
                  height={Math.max(1, bottom - top)}
                  className={
                    p.value >= 0
                      ? "cursor-pointer fill-calculated"
                      : "cursor-pointer fill-refused"
                  }
                />
                <text
                  x={cx}
                  y={top - 3}
                  textAnchor="middle"
                  className="pointer-events-none fill-ink text-[10px] tabular-nums"
                >
                  {fmt(p.value)}
                </text>
                <text
                  x={cx}
                  y={h - 10}
                  textAnchor="middle"
                  className="pointer-events-none fill-granite text-[10px]"
                >
                  {p.period}
                </text>
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}

export function TrendBar({
  runId,
  onPoint,
}: {
  runId: string;
  onPoint?: (fieldKey: string) => void;
}) {
  const [data, setData] = useState<Trends | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .get<Trends>(`/api/runs/${runId}/trends`)
      .then(setData)
      .catch((cause) => setError((cause as Error).message));
  }, [runId]);

  if (error) return null; // never block the Calculations page on a chart fault
  if (data === null) {
    return (
      <Card title="Financial trajectory">
        <div className="px-4 py-6">
          <Spinner />
        </div>
      </Card>
    );
  }
  if (data.series.length === 0) {
    return (
      <Card title="Financial trajectory">
        <Empty>
          No verified historical figures to chart for this run yet. Clear
          revenue, EBITDA, PAT or cash-flow readings through the gate and they
          will appear here.
        </Empty>
      </Card>
    );
  }

  return (
    <Card
      title="Financial trajectory"
      subtitle="Only verified readings are drawn. A refused period is shown as a gap, never as zero."
    >
      <div className="grid gap-2 divide-y divide-ink-10 sm:grid-cols-2 sm:divide-x sm:divide-y-0">
        {data.series.map((s) => (
          <SeriesChart
            key={s.key}
            series={s}
            onPoint={onPoint ?? (() => undefined)}
          />
        ))}
      </div>
    </Card>
  );
}
