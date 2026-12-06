"use client";

import { useFormatter, useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

import { type BarState, heartbeatBars, lastGap, type MachineHeartbeat, STRIP_HOURS, unrecordedMinutes } from "./heartbeats";

const BAR: Record<BarState, string> = {
  received: "h-full bg-success-solid",
  missed: "h-2.5 bg-danger-solid",
  unknown: "h-[3px] bg-neutral-solid",
};

const AXIS_HOURS = [24, 18, 12, 6] as const;

export function HeartbeatStrip({ heartbeat, testId = "heartbeat-strip" }: { heartbeat: MachineHeartbeat; testId?: string }) {
  const t = useTranslations("workers.heartbeat");
  const format = useFormatter();
  const bars = heartbeatBars(heartbeat);
  const unknown = unrecordedMinutes(heartbeat);
  const gap = lastGap(heartbeat);
  const time = (instant: number) => format.dateTime(new Date(instant), { timeStyle: "short" });
  const summary = t("summary", { received: heartbeat.received, missed: heartbeat.missed, unknown, hours: STRIP_HOURS });
  const gaps = heartbeat.gap_count === 0 ? t("noGaps") : t("gaps", { count: heartbeat.gap_count });

  return (
    <div className="flex min-w-0 flex-col gap-2" data-testid={testId}>
      <div
        role="img"
        aria-label={`${summary} ${gaps}`}
        className="grid h-7 grid-cols-[repeat(96,minmax(0,1fr))] items-end gap-px"
        data-received={heartbeat.received}
        data-missed={heartbeat.missed}
      >
        {bars.map((bar) => (
          <span
            key={bar.at}
            className={cn("block w-full rounded-[1px]", BAR[bar.state])}
            title={`${time(bar.at)}: ${t(`states.${bar.state}`)}`}
            data-state={bar.state}
          />
        ))}
      </div>
      <div className="flex justify-between text-xs text-fg-subtle tabular-nums" aria-hidden="true">
        {AXIS_HOURS.map((hours) => (
          <span key={hours} className={cn(hours === 18 || hours === 6 ? "max-sm:hidden" : undefined)}>
            {t("axisAgo", { hours })}
          </span>
        ))}
        <span>{t("axisEnd")}</span>
      </div>
      <p className="text-sm text-pretty tabular-nums" data-testid="heartbeat-summary">
        {summary} {gaps}
        {gap ? <> {t("lastMissed", { minutes: gap.minutes, time: time(gap.start) })}</> : null}
      </p>
      <ul className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-muted-foreground" aria-label={t("legend")}>
        {(["received", "missed", "unknown"] as const).map((state) => (
          <li key={state} className="flex items-center gap-1.5">
            <span className="flex h-3 w-1.5 items-end" aria-hidden="true">
              <span className={cn("block w-full rounded-[1px]", state === "missed" ? "h-1.5 bg-danger-solid" : BAR[state])} />
            </span>
            {t(`states.${state}`)}
          </li>
        ))}
      </ul>
    </div>
  );
}
