"use client";

import {
  Activity,
  CircleDashed,
  Cpu,
  HardDrive,
  Hourglass,
  MemoryStick,
  ShieldAlert,
  TriangleAlert,
  WifiOff,
} from "lucide-react";
import { useTranslations } from "next-intl";

import { useNow } from "@/hooks/use-now";
import { type Machine, machinePills, type MachineState } from "@/lib/machines";

import { StatusPill, type StatusLook } from "./status-badge";

/**
 * The look of each machine state (web/DESIGN.md, Machines view): red while the hub cannot reach it, amber for what a
 * person may act on, cobalt with a live dot while it holds runs, grey for a machine never heard from. A healthy, idle
 * machine has no state and no pill. Only the Workers page and Home show these, so the map lives here.
 */
export const MACHINE_LOOKS = {
  offline_long: { tone: "danger", icon: WifiOff },
  offline: { tone: "danger", icon: WifiOff },
  no_runs_disk: { tone: "attention", icon: HardDrive },
  held_memory: { tone: "attention", icon: MemoryStick },
  quarantined: { tone: "attention", icon: ShieldAlert },
  not_ready: { tone: "attention", icon: TriangleAlert },
  disk_low_soon: { tone: "attention", icon: HardDrive },
  cpu_saturated: { tone: "attention", icon: Cpu },
  draining: { tone: "attention", icon: Hourglass },
  busy: { tone: "running", icon: Activity, dot: "live" },
  never_connected: { tone: "neutral", icon: CircleDashed },
} as const satisfies Record<MachineState, StatusLook>;

const DAY_MS = 86_400_000;

/** Whole days since `value`, or null before the browser's clock is known or without a heartbeat. */
export function daysSince(value: string | null, now: number | null): number | null {
  if (!value || now === null) return null;
  return Math.max(Math.floor((now - Date.parse(value)) / DAY_MS), 0);
}

/** The words of a state: "Offline 55 days", "2 runs", "Disk low soon". */
export function useMachineStateText() {
  const t = useTranslations("workers.machines.states");
  const now = useNow(true);
  return (machine: Pick<Machine, "slots" | "last_heartbeat_at">, state: MachineState): string => {
    if (state === "busy") return t("busy", { runs: machine.slots.held });
    if (state === "offline_long") {
      const days = daysSince(machine.last_heartbeat_at, now);
      return days === null ? t("offline") : t("offline_long", { days });
    }
    return t(state);
  };
}

export function MachineStatePill({ machine, state }: { machine: Pick<Machine, "slots" | "last_heartbeat_at">; state: MachineState }) {
  const text = useMachineStateText();
  return <StatusPill look={MACHINE_LOOKS[state]} label={text(machine, state)} data-testid="machine-state" data-status={state} />;
}

/**
 * A machine's pills: none while it is healthy and idle (a screen reader hears "Healthy, idle"), then its first two
 * states in the hub's order, and "+N" for the rest with them in its tooltip.
 */
export function MachinePills({ machine, className }: { machine: Pick<Machine, "states" | "slots" | "last_heartbeat_at">; className?: string }) {
  const t = useTranslations("workers.machines");
  const text = useMachineStateText();
  const { shown, more } = machinePills(machine);
  if (shown.length === 0) {
    return (
      <span className="sr-only" data-testid="machine-healthy">
        {t("healthy")}
      </span>
    );
  }
  const rest = machine.states.slice(shown.length).map((state) => text(machine, state));
  return (
    <span className={className ?? "flex flex-wrap items-center gap-1.5"}>
      {shown.map((state) => (
        <MachineStatePill key={state} machine={machine} state={state} />
      ))}
      {more > 0 ? (
        <span className="text-xs text-fg-subtle tabular-nums" title={rest.join(", ")} data-testid="machine-more">
          <span aria-hidden="true">{t("more", { count: more })}</span>
          <span className="sr-only">{rest.join(", ")}</span>
        </span>
      ) : null}
    </span>
  );
}
