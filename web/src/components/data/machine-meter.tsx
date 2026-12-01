"use client";

import { useFormatter, useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { cpuMeter, diskMeter, type Machine, type MeterLook, memoryMeter, slotsPct } from "@/lib/machines";
import { cn } from "@/lib/utils";

/** The bar's fill: grey while fine, amber once a person is needed, cobalt for the slots that hold runs. */
const FILL: Record<MeterLook | "slots", string> = {
  quiet: "bg-neutral-solid",
  warning: "bg-attention-solid",
  slots: "bg-running",
};

/**
 * A machine's meter (web/DESIGN.md, Machines view): the figure first, in the row's text, with a short caption after
 * it, and under them a 4 px bar that is only a hint, so the bar is hidden from screen readers. The disk's bar has a
 * 2 px tick where free space falls under the reserve and the hub gives its workers no run.
 */
export function MachineMeter({
  figure,
  caption,
  pct,
  look,
  tick,
  small = false,
  testId,
}: {
  figure: ReactNode;
  caption?: ReactNode;
  pct: number | null;
  look: MeterLook | "slots";
  tick?: { pct: number; label: string } | null;
  small?: boolean;
  testId?: string;
}) {
  return (
    <div className={cn("flex min-w-0 flex-col", small ? "gap-1" : "gap-1.5 min-w-[6.5rem]")} data-testid={testId} data-look={look}>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
        <b className={cn("font-medium whitespace-nowrap tabular-nums", look === "warning" ? "text-attention" : "text-foreground", small && "text-xs")}>
          {figure}
        </b>
        {caption ? <span className="text-xs leading-4 whitespace-nowrap text-fg-subtle">{caption}</span> : null}
      </div>
      {pct === null ? null : (
        <div className="relative h-1 rounded-full bg-border" aria-hidden="true">
          <div className={cn("absolute inset-y-0 left-0 rounded-full", FILL[look])} style={{ width: `${pct}%` }} />
          {tick ? (
            <div className="absolute -top-[3px] h-2.5 w-0.5 rounded-[1px] bg-foreground" style={{ left: `${tick.pct}%` }} title={tick.label} data-testid="meter-tick" />
          ) : null}
        </div>
      )}
    </div>
  );
}

function useNumber() {
  const format = useFormatter();
  return (value: number, digits = 1) => format.number(value, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

export function SlotsMeter({ machine }: { machine: Machine }) {
  const t = useTranslations("workers.machines");
  return (
    <MachineMeter
      figure={
        <>
          <span aria-hidden="true">
            {machine.slots.held} / {machine.slots.total}
          </span>
          <span className="sr-only">{t("slotsLabel", { held: machine.slots.held, total: machine.slots.total })}</span>
        </>
      }
      pct={slotsPct(machine)}
      look="slots"
      testId="machine-slots"
    />
  );
}

/** CPU: its use in per cent, then the load and the cores, or the pressure once saturated. */
export function CpuMeter({ machine, small }: { machine: Machine; small?: boolean }) {
  const t = useTranslations("workers.machines");
  const number = useNumber();
  const meter = cpuMeter(machine);
  if (!meter) return <span className="text-fg-subtle">-</span>;
  const caption =
    meter.pressure !== null
      ? t("cpuPressure", { pressure: Math.round(meter.pressure) })
      : meter.load5 !== null && meter.cores !== null
        ? t("cpuCap", { load: number(meter.load5), cores: meter.cores })
        : null;
  const pct = Math.round(meter.pct);
  return (
    <MachineMeter
      figure={small ? t("short.cpu", { pct }) : `${pct}%`}
      caption={small ? null : caption}
      pct={meter.pct}
      look={meter.look}
      small={small}
      testId="machine-cpu"
    />
  );
}

/** Memory: the share in use, then how much of the total, or the stall while its daemon holds runs back. */
export function MemoryMeter({ machine, small }: { machine: Machine; small?: boolean }) {
  const t = useTranslations("workers.machines");
  const number = useNumber();
  const meter = memoryMeter(machine);
  if (!meter) return <span className="text-fg-subtle">-</span>;
  const caption =
    meter.stall !== null
      ? t("memoryStall", { stall: Math.round(meter.stall) })
      : meter.usedGb !== null && meter.totalGb !== null
        ? t("memoryCap", { used: number(meter.usedGb), total: number(meter.totalGb, 0) })
        : null;
  const pct = Math.round(meter.pct);
  return (
    <MachineMeter
      figure={small ? t("short.memory", { pct }) : `${pct}%`}
      caption={small ? null : caption}
      pct={meter.pct}
      look={meter.look}
      small={small}
      testId="machine-memory"
    />
  );
}

/** Disk: the space free, then the drive's size; the bar is the space used, with the reserve as a tick. */
export function DiskMeter({ machine, small }: { machine: Machine; small?: boolean }) {
  const t = useTranslations("workers.machines");
  const number = useNumber();
  const meter = diskMeter(machine);
  if (!meter) return <span className="text-fg-subtle">-</span>;
  const free = number(meter.freeGb);
  const tick =
    meter.reservePct !== null && meter.reserveGb !== null
      ? { pct: meter.reservePct, label: t("diskTick", { reserve: number(meter.reserveGb, 0) }) }
      : null;
  return (
    <MachineMeter
      figure={small ? t("short.disk", { free: number(meter.freeGb, 0) }) : t("diskFree", { free })}
      caption={small || meter.totalGb === null ? null : t("diskOf", { total: number(meter.totalGb, 0) })}
      pct={meter.usedPct}
      look={meter.look}
      tick={tick}
      small={small}
      testId="machine-disk"
    />
  );
}
