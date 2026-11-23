import { z } from "zod";

// Review pins and versions of a deliverable. A frame pin sits at (x, y) in basis points of the artboard (0 to
// 10000 on each axis), so it stays put whatever size the artboard is drawn at; a timecode pin sits at a time of
// the video in milliseconds.

export const BP = 10_000;
export const SAFE_MARGIN = 0.15;

export const PinInput = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("frame"),
    x: z.number().int().min(0).max(BP),
    y: z.number().int().min(0).max(BP),
    body: z.string().trim().min(1).max(2000),
  }),
  z.object({
    kind: z.literal("timecode"),
    timeMs: z.number().int().min(0).max(6 * 3_600_000),
    body: z.string().trim().min(1).max(2000),
  }),
]);
export type PinInput = z.infer<typeof PinInput>;

/** The pin a click at (clientX, clientY) on an artboard of that rect makes, in basis points; null outside it. */
export function pinAt(rect: { left: number; top: number; width: number; height: number }, clientX: number, clientY: number) {
  const fx = (clientX - rect.left) / rect.width;
  const fy = (clientY - rect.top) / rect.height;
  if (!(fx >= 0 && fx <= 1 && fy >= 0 && fy <= 1)) return null;
  return { x: Math.round(fx * BP), y: Math.round(fy * BP) };
}

/** True when a frame pin lies outside the legal safe area: the inner box SAFE_MARGIN in from every edge. */
export function outsideSafeArea(pin: { x: number; y: number }, margin = SAFE_MARGIN): boolean {
  const lo = margin * BP;
  const hi = BP - lo;
  return pin.x < lo || pin.x > hi || pin.y < lo || pin.y > hi;
}

/** mm:ss.t of a time in milliseconds, for a timecode pin's label. */
export function timecode(ms: number): string {
  const s = Math.floor(ms / 1000);
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}.${Math.floor((ms % 1000) / 100)}`;
}

export interface VersionRow {
  version: number;
  reverted: boolean;
}

/** The version the artboard shows: the latest one not undone. */
export function headOf<T extends VersionRow>(versions: readonly T[]): T | null {
  return versions.filter((v) => !v.reverted).reduce<T | null>((a, v) => (a && a.version > v.version ? a : v), null);
}

/** The version an undo marks reverted (the head), or null when no earlier version would be left to show. */
export function undoTarget<T extends VersionRow>(versions: readonly T[]): T | null {
  const live = versions.filter((v) => !v.reverted);
  return live.length > 1 ? headOf(live) : null;
}

/** The number of the next version: after every version, undone ones included, so a number never repeats. */
export function nextVersion(versions: readonly VersionRow[]): number {
  return versions.reduce((n, v) => Math.max(n, v.version), 0) + 1;
}
