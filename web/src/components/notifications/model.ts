import type { NotificationSettings, NotificationSettingsIn, Tier, TierKind, TierSetting } from "@/lib/notification-queries";

export const TIERS = ["interrupt", "brief", "off"] as const satisfies readonly Tier[];

export const DEFAULT_CHOICE = "default";
export type TierChoice = Tier | typeof DEFAULT_CHOICE;

export const FIRST_KINDS = ["decision", "run_failed", "release", "merge_paused", "machine_stopped", "proposal", "today"] as const satisfies readonly TierKind[];
export const DEFAULT_INTERRUPTS = ["decision", "run_failed", "release", "merge_paused", "machine_stopped"] as const satisfies readonly TierKind[];

export function isDefaultInterrupt(kind: string): boolean {
  return (DEFAULT_INTERRUPTS as readonly string[]).includes(kind);
}

export function tierGroups(tiers: readonly TierSetting[]): { first: TierSetting[]; rest: TierSetting[] } {
  const first = FIRST_KINDS.map((kind) => tiers.find((setting) => setting.kind === kind)).filter((setting): setting is TierSetting => setting !== undefined);
  const rest = tiers.filter((setting) => !(FIRST_KINDS as readonly string[]).includes(setting.kind));
  return { first, rest };
}

export function defaultTier(kind: string): Tier {
  return isDefaultInterrupt(kind) ? "interrupt" : "brief";
}

export function choiceOf(setting: TierSetting): TierChoice {
  return setting.chosen ? setting.tier : DEFAULT_CHOICE;
}

export function tierBody(kind: TierKind, choice: TierChoice): NotificationSettingsIn {
  return { tiers: [{ kind, tier: choice === DEFAULT_CHOICE ? null : choice }] };
}

// The schedule

export const TIME_OF_DAY = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;
export const TIME_ZONE = /^[A-Za-z][A-Za-z0-9_+-]*(\/[A-Za-z0-9_+-]+)*$/;
export const MAX_TIME_ZONE_CHARS = 64;
export const QUIET_START = "22:00";
export const QUIET_END = "07:00";

export type ScheduleDraft = { quiet: boolean; start: string; end: string; timeZone: string; digestAt: string };
export type ScheduleField = "start" | "end" | "timeZone" | "digestAt";
export type ScheduleProblem = "time" | "sameTime" | "timeZone";
export type ScheduleErrors = Partial<Record<ScheduleField, ScheduleProblem>>;

function resolvedZone(zone: string): string {
  try {
    return new Intl.DateTimeFormat("en-US", { timeZone: zone }).resolvedOptions().timeZone;
  } catch {
    return zone;
  }
}

export function sameZone(a: string, b: string): boolean {
  return a === b || resolvedZone(a) === resolvedZone(b);
}

export function scheduleDraft(settings: NotificationSettings, ownZone: string | null): ScheduleDraft {
  const own = settings.time_zone_chosen || ownZone === null || sameZone(ownZone, settings.time_zone) ? null : ownZone;
  return {
    quiet: settings.quiet_hours !== null,
    start: settings.quiet_hours?.start ?? QUIET_START,
    end: settings.quiet_hours?.end ?? QUIET_END,
    timeZone: own ?? settings.time_zone,
    digestAt: settings.digest_at,
  };
}

export function scheduleErrors(draft: ScheduleDraft): ScheduleErrors {
  const errors: ScheduleErrors = {};
  if (draft.quiet) {
    if (!TIME_OF_DAY.test(draft.start)) errors.start = "time";
    if (!TIME_OF_DAY.test(draft.end)) errors.end = "time";
    else if (draft.start === draft.end) errors.end = "sameTime";
  }
  const zone = draft.timeZone.trim();
  if (!zone || zone.length > MAX_TIME_ZONE_CHARS || !TIME_ZONE.test(zone)) errors.timeZone = "timeZone";
  if (!TIME_OF_DAY.test(draft.digestAt)) errors.digestAt = "time";
  return errors;
}

export function scheduleChanged(settings: NotificationSettings, draft: ScheduleDraft): boolean {
  const quiet = settings.quiet_hours;
  if (draft.quiet !== (quiet !== null)) return true;
  if (draft.quiet && quiet !== null && (draft.start !== quiet.start || draft.end !== quiet.end)) return true;
  if (!sameZone(draft.timeZone.trim(), settings.time_zone)) return true;
  return draft.digestAt !== settings.digest_at;
}

export function scheduleBody(draft: ScheduleDraft): NotificationSettingsIn {
  return {
    quiet_hours: draft.quiet ? { start: draft.start, end: draft.end } : null,
    time_zone: draft.timeZone.trim(),
    digest_at: draft.digestAt,
  };
}

export function overnight(start: string, end: string): boolean {
  return end <= start;
}
