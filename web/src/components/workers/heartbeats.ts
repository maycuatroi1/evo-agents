import type { components } from "@/lib/api/schema";

export type MachineHeartbeat = components["schemas"]["MachineHeartbeat"];
export type BarState = "received" | "missed" | "unknown";
export type HeartbeatBar = { at: number; state: BarState; received: number; missed: number };

export const STRIP_HOURS = 24;

export function heartbeatBars(heartbeat: MachineHeartbeat): HeartbeatBar[] {
  return heartbeat.bars.map((bar) => ({
    at: Date.parse(bar.at),
    received: bar.received,
    missed: bar.missed,
    state: bar.missed > 0 ? "missed" : bar.received > 0 ? "received" : "unknown",
  }));
}

export function stripMinutes(heartbeat: Pick<MachineHeartbeat, "since" | "until">): number {
  return Math.max(Math.round((Date.parse(heartbeat.until) - Date.parse(heartbeat.since)) / 60_000), 0);
}

export function unrecordedMinutes(heartbeat: MachineHeartbeat): number {
  return Math.max(stripMinutes(heartbeat) - heartbeat.received - heartbeat.missed, 0);
}

export function lastGap(heartbeat: MachineHeartbeat): { start: number; minutes: number } | null {
  const gap = heartbeat.gaps.at(-1);
  return gap ? { start: Date.parse(gap.start), minutes: gap.minutes } : null;
}
