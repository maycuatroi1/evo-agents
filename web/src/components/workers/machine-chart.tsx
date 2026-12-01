"use client";

import { Area, AreaChart, ReferenceLine, XAxis, YAxis } from "recharts";

import { type ChartConfig, ChartContainer } from "@/components/ui/chart";
import type { ChartPoint } from "@/lib/machine-page";

/** A chart of the Health card: 110 px high, the width of its panel. */
export const MACHINE_CHART_HEIGHT = 110;

const CONFIG = { value: { label: "value", color: "var(--chart-1)" } } satisfies ChartConfig;

export type ChartLine = { value: number; color: string; dashed?: boolean };

/**
 * One series of a machine's Health card, drawn by Recharts through shadcn's chart (web/DESIGN.md, Charts and Machine
 * page): the measure in `chart-1` over a `brand-soft` area, `chart-grid` rules at the top and bottom of its scale, and
 * its thresholds as lines across. A bucket the hub has no sample of breaks the line. It is drawn for the eye only:
 * the panel names the value, the peak and the thresholds in words, so the chart is hidden from assistive technology.
 * Loaded on demand (`next/dynamic`), so Recharts is not in the page's first load.
 */
export default function MachineChart({
  points,
  domain,
  start,
  end,
  lines,
}: {
  points: readonly ChartPoint[];
  domain: [number, number];
  start: number;
  end: number;
  lines: readonly ChartLine[];
}) {
  return (
    <ChartContainer
      config={CONFIG}
      className="aspect-auto h-full w-full"
      initialDimension={{ width: 320, height: MACHINE_CHART_HEIGHT }}
      data-testid="machine-chart-svg"
    >
      <AreaChart data={[...points]} margin={{ top: 4, right: 2, bottom: 2, left: 2 }} accessibilityLayer={false}>
        <XAxis dataKey="at" type="number" domain={[start, end]} hide allowDataOverflow />
        <YAxis hide domain={domain} allowDataOverflow />
        <ReferenceLine y={domain[0]} stroke="var(--chart-grid)" strokeWidth={1} />
        <ReferenceLine y={domain[1]} stroke="var(--chart-grid)" strokeWidth={1} />
        {lines.map((line) => (
          <ReferenceLine
            key={`${line.value}-${line.color}`}
            y={line.value}
            stroke={line.color}
            strokeWidth={1.5}
            strokeDasharray={line.dashed ? "4 3" : undefined}
          />
        ))}
        <Area
          dataKey="value"
          type="linear"
          stroke="var(--color-value)"
          strokeWidth={1.5}
          strokeLinejoin="round"
          strokeLinecap="round"
          fill="var(--brand-soft)"
          fillOpacity={1}
          connectNulls={false}
          isAnimationActive={false}
          activeDot={false}
          dot={false}
        />
      </AreaChart>
    </ChartContainer>
  );
}
