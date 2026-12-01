import type { components } from "@/lib/api/schema";

/**
 * The heartbeat strip of a machine's page and of a worker's page: 96 bars of 15 minutes over the last 24 hours, from
 * the minutes the hub recorded (GET /v1/machines/{key}, `heartbeat`; docs/workers.md, Machines). A minute with a sample
 * had a heartbeat; one without, after the first sample the hub keeps, missed it; one before that was not recorded. A
 * worker's page reads the same with `?worker=`, its own minutes alone. Nothing is kept in the browser.
 */

export type MachineHeartbeat = components["schemas"]["MachineHeartbeat"];
export type BarState = "received" | "missed" | "unknown";
export type HeartbeatBar = { at: number; state: BarState; received: number; missed: number };

/** The hours the strip covers. */
export const STRIP_HOURS = 24;

/** A bar is missed when one of its minutes missed a heartbeat, received when every minute it recorded had one. */
export function heartbeatBars(heartbeat: MachineHeartbeat): HeartbeatBar[] {
  return heartbeat.bars.map((bar) => ({
    at: Date.parse(bar.at),
    received: bar.received,
    missed: bar.missed,
    state: bar.missed > 0 ? "missed" : bar.received > 0 ? "received" : "unknown",
  }));
}

/** The minutes the strip covers: 1,440, the minutes of the last 24 hours up to and with the current one. */
export function stripMinutes(heartbeat: Pick<MachineHeartbeat, "since" | "until">): number {
  return Math.max(Math.round((Date.parse(heartbeat.until) - Date.parse(heartbeat.since)) / 60_000), 0);
}

/** The minutes the hub had not recorded yet: before its first sample of the machine, or of the worker. */
export function unrecordedMinutes(heartbeat: MachineHeartbeat): number {
  return Math.max(stripMinutes(heartbeat) - heartbeat.received - heartbeat.missed, 0);
}

/** The newest gap, the one the summary names; null without one. */
export function lastGap(heartbeat: MachineHeartbeat): { start: number; minutes: number } | null {
  const gap = heartbeat.gaps.at(-1);
  return gap ? { start: Date.parse(gap.start), minutes: gap.minutes } : null;
}
