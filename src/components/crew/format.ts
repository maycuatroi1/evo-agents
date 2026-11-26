import type { Translate } from "@/lib/i18n";
import type { LaneStatus, Progress } from "@/lib/crew/timeline";

// The crew screen's words for times, sums and states, in the person's language.

export function clock(locale: string, at: number): string {
  return new Intl.DateTimeFormat(locale, { hour: "2-digit", minute: "2-digit", hour12: false }).format(at);
}

export function usd(n: number): string {
  return n.toFixed(2);
}

export function duration(t: Translate, ms: number): string {
  const s = Math.round(ms / 1000);
  if (s < 60) return t("crew.time.s", { s });
  const m = Math.round(s / 60);
  if (m < 60) return t("crew.time.m", { m });
  return t("crew.time.hm", { h: Math.floor(m / 60), m: m % 60 });
}

export function pct(p: Progress): number | null {
  return p && p.total > 0 ? Math.round((p.done / p.total) * 100) : null;
}

export function laneText(t: Translate, s: LaneStatus): string {
  switch (s.kind) {
    case "running": {
      const n = pct(s.progress);
      return n === null ? t("crew.lane.running", { task: s.task }) : t("crew.lane.runningPct", { task: s.task, pct: n });
    }
    case "waiting":
      return t(s.reason === "person" ? "crew.lane.waitPerson" : "crew.lane.waitTask", { task: s.task });
    case "next":
      return t("crew.lane.next", { task: s.task });
    case "checked":
      return t("crew.lane.checked", { count: s.count });
    case "stopped":
      return t("crew.lane.stopped");
    case "idle":
      return t("crew.lane.idle");
  }
}

/** The colour token of a lane status line: the words say the same. */
export function laneTone(s: LaneStatus): string {
  return s.kind === "running" ? "text-signal-ink" : s.kind === "waiting" ? "text-warn" : "text-ink-3";
}
