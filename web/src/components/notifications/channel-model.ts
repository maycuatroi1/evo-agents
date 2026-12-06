import type { ChannelProject, ChannelTier, ChannelTierChoice, ChannelTierValue, NoticeKindCount, NotificationSettings, NotificationSettingsIn, Tier, TierSetting } from "@/lib/notification-queries";

import { DEFAULT_CHOICE, defaultTier, FIRST_KINDS, TIME_OF_DAY } from "./model";

export const CHANNEL_TIER_VALUES = ["now", "digest", "off"] as const satisfies readonly ChannelTierValue[];
export type ChannelChoice = ChannelTierValue | typeof DEFAULT_CHOICE;

export const MAX_DIGEST_TIMES = 6;
export const NEW_DIGEST_TIME = "16:00";

export function channelsOf(tiers: readonly ChannelTier[]): string[] {
  return [...new Set(tiers.map((row) => row.channel))];
}

export function countOf(counts: readonly NoticeKindCount[], kind: string): number {
  return counts.find((row) => row.kind === kind)?.count ?? 0;
}

export function channelTierChoice(channel: string, kind: string, choice: ChannelChoice): ChannelTierChoice {
  return { channel, kind, tier: choice === DEFAULT_CHOICE ? null : choice };
}

export function channelTierBody(channel: string, kind: string, choice: ChannelChoice): NotificationSettingsIn {
  return { channel_tiers: [channelTierChoice(channel, kind, choice)] };
}

export const PUSH_CHANNEL = "push";

export const PUSH_AS_CHANNEL: Record<Tier, ChannelTierValue> = { interrupt: "now", brief: "digest", off: "off" };
export const CHANNEL_AS_PUSH: Record<ChannelTierValue, Tier> = { now: "interrupt", digest: "brief", off: "off" };

export type TierCell = { tier: ChannelTierValue; chosen: boolean; suggested: ChannelTierValue };
export type KindRow = { kind: string; group: ChannelTierValue; count: number; cells: Partial<Record<string, TierCell>> };
export type KindGroup = { tier: ChannelTierValue; rows: KindRow[] };
export type KindTable = { columns: string[]; groups: KindGroup[] };

function cellOfChannel(row: ChannelTier): TierCell {
  return { tier: row.tier, chosen: row.chosen, suggested: row.suggested };
}

function cellOfPush(setting: TierSetting): TierCell {
  return { tier: PUSH_AS_CHANNEL[setting.tier], chosen: setting.chosen, suggested: PUSH_AS_CHANNEL[defaultTier(setting.kind)] };
}

export function kindTable(
  channelTiers: readonly ChannelTier[],
  pushTiers: readonly TierSetting[] | null,
  counts: readonly NoticeKindCount[] = [],
): KindTable {
  const columns = [...channelsOf(channelTiers), ...(pushTiers ? [PUSH_CHANNEL] : [])];
  const rows = new Map<string, KindRow>();
  const rowOf = (kind: string) => {
    let row = rows.get(kind);
    if (!row) {
      row = { kind, group: "digest", count: countOf(counts, kind), cells: {} };
      rows.set(kind, row);
    }
    return row;
  };
  for (const tier of channelTiers) rowOf(tier.kind).cells[tier.channel] = cellOfChannel(tier);
  for (const setting of pushTiers ?? []) rowOf(setting.kind).cells[PUSH_CHANNEL] = cellOfPush(setting);
  for (const row of rows.values()) {
    const chat = columns.map((column) => (column === PUSH_CHANNEL ? undefined : row.cells[column])).find((cell) => cell !== undefined);
    row.group = (chat ?? row.cells[PUSH_CHANNEL])?.suggested ?? "digest";
  }
  const first = (kind: string) => {
    const at = (FIRST_KINDS as readonly string[]).indexOf(kind);
    return at < 0 ? FIRST_KINDS.length : at;
  };
  const groups = CHANNEL_TIER_VALUES.map((tier) => ({
    tier,
    rows: [...rows.values()].filter((row) => row.group === tier).sort((a, b) => first(a.kind) - first(b.kind) || b.count - a.count || a.kind.localeCompare(b.kind)),
  })).filter((group) => group.rows.length > 0);
  return { columns, groups };
}

export function shownAtFirst(row: KindRow): boolean {
  return (
    row.group === "now" ||
    (FIRST_KINDS as readonly string[]).includes(row.kind) ||
    row.count > 0 ||
    Object.values(row.cells).some((cell) => cell?.chosen)
  );
}

export type Impact = Record<ChannelTierValue, number>;

export function impactOf(table: KindTable): Record<string, Impact> {
  const impact: Record<string, Impact> = Object.fromEntries(table.columns.map((column) => [column, { now: 0, digest: 0, off: 0 }]));
  for (const group of table.groups) {
    for (const row of group.rows) {
      for (const column of table.columns) {
        const cell = row.cells[column];
        if (cell) impact[column][cell.tier] += row.count;
      }
    }
  }
  return impact;
}

export function cellBody(column: string, kind: string, tier: ChannelTierValue): NotificationSettingsIn {
  return column === PUSH_CHANNEL ? { tiers: [{ kind, tier: CHANNEL_AS_PUSH[tier] }] } : channelTierBody(column, kind, tier);
}

export function resetBody(table: KindTable): NotificationSettingsIn | null {
  const channelTiers: ChannelTierChoice[] = [];
  const tiers: { kind: string; tier: null }[] = [];
  for (const group of table.groups) {
    for (const row of group.rows) {
      for (const column of table.columns) {
        if (!row.cells[column]?.chosen) continue;
        if (column === PUSH_CHANNEL) tiers.push({ kind: row.kind, tier: null });
        else channelTiers.push(channelTierChoice(column, row.kind, DEFAULT_CHOICE));
      }
    }
  }
  if (channelTiers.length === 0 && tiers.length === 0) return null;
  return { ...(channelTiers.length > 0 ? { channel_tiers: channelTiers } : {}), ...(tiers.length > 0 ? { tiers } : {}) };
}

export function withPending(cell: TierCell, pending: ChannelTierValue | null): TierCell {
  return pending === null ? cell : { ...cell, tier: pending, chosen: true };
}

// Digest times

export type DigestProblem = "time" | "twice" | "none";

export function digestProblem(times: readonly string[]): DigestProblem | null {
  if (times.length === 0) return "none";
  if (times.some((time) => !TIME_OF_DAY.test(time))) return "time";
  if (new Set(times).size !== times.length) return "twice";
  return null;
}

export function sortedTimes(times: readonly string[]): string[] {
  return [...times].sort();
}

export function digestTimesChanged(settings: NotificationSettings, times: readonly string[]): boolean {
  const held = settings.digest_times ?? [];
  const next = sortedTimes(times);
  return next.length !== held.length || next.some((time, at) => time !== held[at]);
}

export function nextDigestTime(times: readonly string[]): string {
  const last = [...times].filter((time) => TIME_OF_DAY.test(time)).sort().at(-1);
  if (!last) return NEW_DIGEST_TIME;
  const hour = Number(last.slice(0, 2)) + 1;
  const candidate = `${String(hour).padStart(2, "0")}${last.slice(2)}`;
  return hour > 23 || times.includes(candidate) ? NEW_DIGEST_TIME : candidate;
}

// Quiet channels, projects

export function quietChannelChoices(tiers: readonly ChannelTier[]): string[] {
  return [PUSH_CHANNEL, ...channelsOf(tiers).filter((channel) => channel !== PUSH_CHANNEL)];
}

export function toggled(list: readonly string[], value: string, on: boolean): string[] {
  const rest = list.filter((item) => item !== value);
  return on ? [...rest, value] : rest;
}

export function projectBody(project: string, on: boolean): NotificationSettingsIn {
  return { channel_projects: [{ project, on } satisfies ChannelProject] };
}
