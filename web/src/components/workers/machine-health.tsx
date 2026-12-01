"use client";

import dynamic from "next/dynamic";
import { usePathname, useSearchParams } from "next/navigation";
import { useFormatter, useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Segmented } from "@/components/data/segmented";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  chartPeak,
  chartPoints,
  chartSpan,
  CPU_SATURATED_LINE,
  diskLines,
  diskTrend,
  heldBackInRange,
  MACHINE_RANGES,
  MEMORY_STALL_MAX,
  type MachineDetail,
  type MachineRange,
  RANGE_MS,
  rangeTicks,
  readRange,
} from "@/lib/machine-page";
import { cpuMeter, diskMeter, memoryMeter } from "@/lib/machines";
import { cn } from "@/lib/utils";

import type { ChartLine } from "./machine-chart";

const CHART_HEIGHT = "h-[110px]";

const MachineChart = dynamic(() => import("./machine-chart"), {
  ssr: false,
  loading: () => <Skeleton className={cn(CHART_HEIGHT, "w-full")} />,
});

/** The range of the Health card and a way to change it, kept in the URL as `?range=` (24 hours when absent). */
export function useMachineRange(): [MachineRange, (range: MachineRange) => void] {
  const params = useSearchParams();
  const pathname = usePathname();
  const set = (range: MachineRange) => {
    const next = new URLSearchParams(params.toString());
    if (range === "24h") next.delete("range");
    else next.set("range", range);
    const text = next.toString();
    window.history.replaceState(null, "", `${pathname}${text ? `?${text}` : ""}`);
  };
  return [readRange(params), set];
}

function useNumber() {
  const format = useFormatter();
  return (value: number, digits = 1) => format.number(value, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

/** "21 h ago", "3 min ago", "2 days ago": how long before the end of the range. */
function useAgo() {
  const t = useTranslations("workers.machine.health");
  return (at: number, end: number) => {
    const minutes = Math.max(Math.round((end - at) / 60_000), 0);
    if (minutes < 60) return t("agoMinutes", { count: minutes });
    if (minutes < 48 * 60) return t("agoHours", { count: Math.round(minutes / 60) });
    return t("agoDays", { count: Math.round(minutes / 1440) });
  };
}

/** A threshold in the legend: a short rule in its colour, then its value and what it means. */
function LegendLine({ color, dashed, children }: { color: string; dashed?: boolean; children: ReactNode }) {
  return (
    <li className="flex items-center gap-1.5">
      <span
        className="inline-block h-0 w-3.5 shrink-0 border-t-[1.5px]"
        style={{ borderColor: color, borderStyle: dashed ? "dashed" : "solid" }}
        aria-hidden="true"
      />
      {children}
    </li>
  );
}

/** One panel: the metric now in words and figures, its chart over the range, its thresholds and its peak. */
function Panel({
  title,
  figure,
  caption,
  warning,
  label,
  chart,
  legend,
  peak,
  range,
  testId,
}: {
  title: string;
  figure: string;
  caption: ReactNode;
  warning?: boolean;
  label: string;
  chart: ReactNode;
  legend: ReactNode;
  peak: ReactNode;
  range: MachineRange;
  testId: string;
}) {
  const t = useTranslations("workers.machine.health");
  const ticks = rangeTicks(range);
  return (
    <section className="flex min-w-0 flex-col gap-2" aria-label={title} data-testid={testId}>
      <h3 className="text-[13px] leading-[18px] font-medium text-muted-foreground">{title}</h3>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
        <b className={cn("text-xl font-semibold tabular-nums", warning ? "text-attention" : "text-foreground")} data-testid={`${testId}-figure`}>
          {figure}
        </b>
        <span className="text-xs text-muted-foreground tabular-nums">{caption}</span>
      </div>
      <div role="img" aria-label={label} className={cn(CHART_HEIGHT, "w-full min-w-0")} data-testid={`${testId}-chart`}>
        {chart}
      </div>
      <div className="flex justify-between text-[11px] leading-4 text-fg-subtle tabular-nums" aria-hidden="true">
        {ticks.map(({ ago, unit }, index) => (
          <span key={ago} className={cn(index === 1 || index === 3 ? "max-sm:hidden" : undefined)}>
            {ago === 0 ? t("tickNow") : index === 0 ? t(`tickAgo.${unit}`, { count: ago }) : t(`tick.${unit}`, { count: ago })}
          </span>
        ))}
      </div>
      <ul className="flex flex-col gap-1 text-xs text-muted-foreground tabular-nums">{legend}</ul>
      <p className="text-xs text-foreground tabular-nums" data-testid={`${testId}-peak`}>
        {peak}
      </p>
    </section>
  );
}

/**
 * Health (web/DESIGN.md, Machine page): CPU, memory and disk over 1 hour, 24 hours or 7 days, from the samples the hub
 * records each minute and buckets (1, 5 or 30 minutes). Every value a chart shows is written beside it: the figure now,
 * the thresholds and the peak of the range, so nothing is told by colour or shape alone.
 */
export function MachineHealth({ machine, range }: { machine: MachineDetail; range: MachineRange }) {
  const t = useTranslations("workers.machine.health");
  const tRange = useTranslations("workers.machine.range");
  const [, setRange] = useMachineRange();
  const number = useNumber();
  const ago = useAgo();
  const end = Date.parse(machine.heartbeat.until) + 60_000;
  const start = end - RANGE_MS[range];
  const samples = machine.samples;
  const over = tRange(range);
  const cpu = cpuMeter(machine);
  const memory = memoryMeter(machine);
  const disk = diskMeter(machine);
  const lines = diskLines(machine.disk);
  const trend = diskTrend(samples, machine.disk);
  const held = heldBackInRange(samples);

  const series = (metric: "cpu" | "memory" | "disk") => chartPoints(samples, metric, machine.bucket_minutes);
  const spanText = (metric: "cpu" | "memory" | "disk", unit: "pct" | "gb") => {
    const span = chartSpan(series(metric));
    if (!span) return t("chartEmpty", { range: over });
    const show = (value: number) => (unit === "pct" ? `${Math.round(value)}%` : `${number(value)} GB`);
    return t("chartSpan", { range: over, min: show(span.min), max: show(span.max) });
  };
  const chart = (metric: "cpu" | "memory" | "disk", domain: [number, number], chartLines: ChartLine[]) =>
    samples.length === 0 ? (
      <div className="flex h-full items-center justify-center rounded-sm border border-dashed text-xs text-fg-subtle">{t("noSamples")}</div>
    ) : (
      <MachineChart points={series(metric)} domain={domain} start={start} end={end} lines={chartLines} />
    );

  const cpuPeak = chartPeak(samples, "cpu");
  const memoryPeak = chartPeak(samples, "memory");
  const diskLow = chartPeak(samples, "disk");
  const diskSpan = chartSpan(series("disk"));
  const diskTop = Math.max(diskSpan?.max ?? 0, lines?.lowSoonGb ?? 0, 1) * 1.15;
  const stall = machine.memory?.stall_pct;
  const attention = "var(--attention-solid)";
  const danger = "var(--danger-solid)";
  const neutral = "var(--neutral-solid)";

  return (
    <Card data-testid="machine-health">
      <CardHeader className="sm:grid-cols-[1fr_auto]">
        <CardTitle>
          <h2>{t("title")}</h2>
        </CardTitle>
        <CardDescription>{t("description")}</CardDescription>
        <Segmented
          label={t("rangeLabel")}
          className="sm:col-start-2 sm:row-span-2 sm:row-start-1 sm:self-center max-sm:grid max-sm:w-full max-sm:grid-cols-3 max-sm:[&>button]:justify-center"
          value={range}
          onChange={setRange}
          options={MACHINE_RANGES.map((value) => ({ value, label: tRange(value), testId: `machine-range-${value}` }))}
        />
      </CardHeader>
      <CardContent className="grid min-w-0 gap-6 md:grid-cols-3">
        <Panel
          title={t("cpu")}
          testId="health-cpu"
          range={range}
          figure={cpu ? `${Math.round(cpu.pct)}%` : "-"}
          warning={cpu?.look === "warning"}
          caption={
            cpu && cpu.load5 !== null && cpu.cores !== null ? t("cpuCaption", { load: number(cpu.load5), cores: cpu.cores }) : null
          }
          label={`${t("cpu")}: ${spanText("cpu", "pct")}`}
          chart={chart("cpu", [0, 100], [{ value: CPU_SATURATED_LINE, color: neutral, dashed: true }])}
          legend={
            <LegendLine color={neutral} dashed>
              {t("cpuLine", { pct: CPU_SATURATED_LINE })}
            </LegendLine>
          }
          peak={cpuPeak ? t("peakPct", { value: Math.round(cpuPeak.value), ago: ago(cpuPeak.at, end) }) : t("noPeak")}
        />
        <Panel
          title={t("memory")}
          testId="health-memory"
          range={range}
          figure={memory ? `${Math.round(memory.pct)}%` : "-"}
          warning={memory?.look === "warning"}
          caption={
            memory && memory.usedGb !== null && memory.totalGb !== null
              ? typeof stall === "number"
                ? t("memoryCaptionStall", { used: number(memory.usedGb), total: number(memory.totalGb, 0), stall: number(stall) })
                : t("memoryCaption", { used: number(memory.usedGb), total: number(memory.totalGb, 0) })
              : null
          }
          label={`${t("memory")}: ${spanText("memory", "pct")}`}
          chart={chart("memory", [0, 100], [])}
          legend={<li>{held ? t("heldBack", { stall: MEMORY_STALL_MAX }) : t("notHeldBack")}</li>}
          peak={memoryPeak ? t("peakPct", { value: Math.round(memoryPeak.value), ago: ago(memoryPeak.at, end) }) : t("noPeak")}
        />
        <Panel
          title={t("disk")}
          testId="health-disk"
          range={range}
          figure={disk ? `${number(disk.freeGb)} GB` : "-"}
          warning={disk?.look === "warning"}
          caption={
            disk && disk.totalGb !== null
              ? t("diskCaption", { pct: number((100 * disk.freeGb) / disk.totalGb), total: number(disk.totalGb, 0) })
              : disk
                ? t("diskCaptionNoTotal")
                : null
          }
          label={`${t("disk")}: ${spanText("disk", "gb")}`}
          chart={chart(
            "disk",
            [0, diskTop],
            lines
              ? [
                  { value: lines.lowSoonGb, color: attention, dashed: true },
                  { value: lines.reserveGb, color: danger },
                ]
              : [],
          )}
          legend={
            lines ? (
              <>
                <LegendLine color={attention} dashed>
                  {t("lowSoonLine", { gb: number(lines.lowSoonGb, 0) })}
                </LegendLine>
                <LegendLine color={danger}>{t("reserveLine", { gb: number(lines.reserveGb, 0) })}</LegendLine>
              </>
            ) : (
              <li>{t("noReserve")}</li>
            )
          }
          peak={
            <>
              {trend
                ? Math.abs(trend.changeGb) < 0.05
                  ? t("diskSteady")
                  : t(trend.changeGb < 0 ? "diskDown" : "diskUp", { gb: number(Math.abs(trend.changeGb)), hours: Math.round(trend.spanMs / 3_600_000) })
                : null}
              {trend && diskLow ? " " : null}
              {diskLow ? t("diskLowest", { value: number(diskLow.value), ago: ago(diskLow.at, end) }) : trend ? null : t("noPeak")}
            </>
          }
        />
      </CardContent>
    </Card>
  );
}
