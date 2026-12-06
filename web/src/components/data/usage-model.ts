import type { components } from "@/lib/api/schema";

type AccountUsage = components["schemas"]["AccountUsage"];

export const WARN_PERCENT = 80;

const MINUTE = 60_000;
const DAY = 24 * 60 * MINUTE;
export const UNNAMED = "";

export type UsageTone = "normal" | "warning" | "danger";

export type UsageWindowView = {
  name: string;
  percent: number | null;
  resetsAt: string | null;
  reset: boolean;
  limited: boolean;
  tone: UsageTone;
};

export function sharePercent(share: number | null | undefined): number | null {
  if (typeof share !== "number" || !Number.isFinite(share)) return null;
  return Math.round(Math.min(Math.max(share, 0), 1) * 100);
}

function rank(name: string): number {
  if (name === "five_hour") return 0;
  if (name.startsWith("five_hour_")) return 1;
  if (name === "seven_day") return 2;
  if (name.startsWith("seven_day_")) return 3;
  return 4;
}

const passed = (at: string | null | undefined, now: number) => {
  const time = at ? Date.parse(at) : Number.NaN;
  return Number.isFinite(time) && time <= now;
};

export function usageWindows(usage: AccountUsage | null | undefined, now: number): UsageWindowView[] {
  if (!usage) return [];
  const windows = { ...usage.windows };
  const named = usage.rate_limit_type ?? (Object.keys(windows).length === 0 ? UNNAMED : null);
  if (named !== null) {
    const own = windows[named] ?? {};
    windows[named] = { utilization: own.utilization ?? usage.utilization, resets_at: own.resets_at ?? usage.resets_at };
  }
  return Object.entries(windows)
    .map(([name, window]): UsageWindowView => {
      const resetsAt = window.resets_at ?? null;
      const reset = passed(resetsAt, now);
      const limited = !reset && usage.status === "rejected" && name === named;
      const percent = reset ? 0 : (sharePercent(window.utilization) ?? (limited ? 100 : null));
      const tone = limited || (percent ?? 0) >= 100 ? "danger" : (percent ?? 0) >= WARN_PERCENT ? "warning" : "normal";
      return { name, percent, resetsAt, reset, limited, tone };
    })
    .filter((window) => window.percent !== null || window.resetsAt !== null)
    .sort((a, b) => rank(a.name) - rank(b.name) || a.name.localeCompare(b.name));
}

export function usageStatus(usage: AccountUsage, now: number): AccountUsage["status"] {
  const resetsAt = usage.resets_at ?? (usage.rate_limit_type ? usage.windows?.[usage.rate_limit_type]?.resets_at : null);
  return usage.status !== "allowed" && passed(resetsAt, now) ? "allowed" : usage.status;
}

export type WindowLabel =
  | { key: "five_hour" | "seven_day" | "monthly" | "unnamed" }
  | { key: "session" | "weekly"; model: string }
  | { key: "other"; text: string };

const words = (name: string) => name.split(/[_.-]+/).filter(Boolean);
const capital = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

export function windowLabel(name: string): WindowLabel {
  if (name === UNNAMED) return { key: "unnamed" };
  if (name === "five_hour" || name === "seven_day" || name === "monthly") return { key: name };
  for (const [prefix, key] of [["five_hour_", "session"], ["seven_day_", "weekly"]] as const) {
    const model = words(name.slice(prefix.length));
    if (name.startsWith(prefix) && model.length > 0) return { key, model: model.map(capital).join(" ") };
  }
  const text = words(name).join(" ");
  return { key: "other", text: capital(text || name) };
}

export type ResetWhen =
  | { kind: "in"; hours: number; minutes: number }
  | { kind: "weekday" | "date" | "past"; at: Date };

export function resetWhen(resetsAt: string, now: number): ResetWhen {
  const at = new Date(resetsAt);
  const left = at.getTime() - now;
  if (left <= 0) return { kind: "past", at };
  if (left <= DAY) {
    const minutes = Math.ceil(left / MINUTE);
    return { kind: "in", hours: Math.floor(minutes / 60), minutes: minutes % 60 };
  }
  return { kind: left < 7 * DAY ? "weekday" : "date", at };
}

const WEEK = 7 * DAY;
export const PACE_SLACK = 5;

export type WeeklyPace = { state: "ahead" | "behind" | "on"; points: number; expected: number };

export function weeklyPace(window: Pick<UsageWindowView, "percent" | "resetsAt" | "reset">, now: number): WeeklyPace | null {
  if (window.percent === null || window.resetsAt === null || window.reset) return null;
  const left = Date.parse(window.resetsAt) - now;
  if (!Number.isFinite(left) || left <= 0 || left > WEEK) return null;
  const expected = Math.round(((WEEK - left) / WEEK) * 100);
  const gap = window.percent - expected;
  const state = Math.abs(gap) < PACE_SLACK ? "on" : gap > 0 ? "ahead" : "behind";
  return { state, points: Math.abs(gap), expected };
}

export const isWeekly = (name: string) => name === "seven_day" || name.startsWith("seven_day_");
