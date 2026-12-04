import type { ChannelProject, ChannelTier, ChannelTierChoice, ChannelTierValue, NoticeKindCount, NotificationSettings, NotificationSettingsIn, Tier, TierSetting } from "@/lib/notification-queries";

import { DEFAULT_CHOICE, defaultTier, FIRST_KINDS, TIME_OF_DAY } from "./model";

/**
 * The pure parts of the chat channels' settings (docs/notifications.md, Channels): the table of each kind of
 * notification on each chat channel and on push, grouped as the hub suggests them, what the last 10 days would have
 * done under it, the digest times a member edits as a list, and the bodies the page PUTs.
 */

/** `notices.CHANNEL_TIERS`: sent at once; kept for the digest; not sent to the channel (the Inbox still has it). */
export const CHANNEL_TIER_VALUES = ["now", "digest", "off"] as const satisfies readonly ChannelTierValue[];
export type ChannelChoice = ChannelTierValue | typeof DEFAULT_CHOICE;

/** `push.MAX_DIGEST_TIMES`: the digest times one member keeps. */
export const MAX_DIGEST_TIMES = 6;
/** The hub's own digest times, offered when the member adds one to the hub's list. */
export const NEW_DIGEST_TIME = "16:00";

/** The kinds of chat channel the member linked and the hub sends, in the hub's order. */
export function channelsOf(tiers: readonly ChannelTier[]): string[] {
  return [...new Set(tiers.map((row) => row.channel))];
}

/** How many notifications of a kind the member got in the last 10 days. */
export function countOf(counts: readonly NoticeKindCount[], kind: string): number {
  return counts.find((row) => row.kind === kind)?.count ?? 0;
}

/** The choice that sets one kind on one channel, or puts it back to the suggested tier. */
export function channelTierChoice(channel: string, kind: string, choice: ChannelChoice): ChannelTierChoice {
  return { channel, kind, tier: choice === DEFAULT_CHOICE ? null : choice };
}

export function channelTierBody(channel: string, kind: string, choice: ChannelChoice): NotificationSettingsIn {
  return { channel_tiers: [channelTierChoice(channel, kind, choice)] };
}

// The table of kinds: a row for each kind of notification, a column for each chat channel the member linked and one
// for push, each cell the kind's tier there.

/** The column of the member's push devices, beside their chat channels. */
export const PUSH_CHANNEL = "push";

/**
 * Push's tiers in the words of the chat channels (docs/notifications.md, Tiers): interrupt pushes at once, brief keeps
 * the notification for Today's summary, off leaves it in the Inbox.
 */
export const PUSH_AS_CHANNEL: Record<Tier, ChannelTierValue> = { interrupt: "now", brief: "digest", off: "off" };
export const CHANNEL_AS_PUSH: Record<ChannelTierValue, Tier> = { now: "interrupt", digest: "brief", off: "off" };

/** One kind on one channel: the tier that holds, whether someone chose it, and the tier that holds without a choice. */
export type TierCell = { tier: ChannelTierValue; chosen: boolean; suggested: ChannelTierValue };
/** A kind of notification as the table shows it; a channel the kind never reaches has no cell. */
export type KindRow = { kind: string; group: ChannelTierValue; count: number; cells: Partial<Record<string, TierCell>> };
export type KindGroup = { tier: ChannelTierValue; rows: KindRow[] };
export type KindTable = { columns: string[]; groups: KindGroup[] };

function cellOfChannel(row: ChannelTier): TierCell {
  return { tier: row.tier, chosen: row.chosen, suggested: row.suggested };
}

function cellOfPush(setting: TierSetting): TierCell {
  return { tier: PUSH_AS_CHANNEL[setting.tier], chosen: setting.chosen, suggested: PUSH_AS_CHANNEL[defaultTier(setting.kind)] };
}

/**
 * The table of a member's settings, or of a project's defaults (no push, no counts): a column for each chat channel in
 * the hub's order, then push; a row for each kind either names, in a group for the tier the hub suggests on the chat
 * channels (on push for a kind only push has), now first. In a group the kinds the page names first come first, then
 * the most frequent of the last 10 days, then by name. A group without a row is left out.
 */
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

/**
 * Whether a row shows before the member asks for every kind: one that needs them, one the page names first, one they
 * got lately, one chosen on some channel.
 */
export function shownAtFirst(row: KindRow): boolean {
  return (
    row.group === "now" ||
    (FIRST_KINDS as readonly string[]).includes(row.kind) ||
    row.count > 0 ||
    Object.values(row.cells).some((cell) => cell?.chosen)
  );
}

/** What the notifications of the last 10 days would have done on each column under the tiers shown. */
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

/** One cell's change: a tier of a chat channel, or of push in its own words. */
export function cellBody(column: string, kind: string, tier: ChannelTierValue): NotificationSettingsIn {
  return column === PUSH_CHANNEL ? { tiers: [{ kind, tier: CHANNEL_AS_PUSH[tier] }] } : channelTierBody(column, kind, tier);
}

/** Every cell someone chose, each back to the tier that holds without a choice; null when none was chosen. */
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

/** A cell with the choice on its way to the hub in place of the one it holds. */
export function withPending(cell: TierCell, pending: ChannelTierValue | null): TierCell {
  return pending === null ? cell : { ...cell, tier: pending, chosen: true };
}

// Digest times

export type DigestProblem = "time" | "twice" | "none";

/** What is wrong with a list of digest times as the hub would refuse it; null when nothing is. */
export function digestProblem(times: readonly string[]): DigestProblem | null {
  if (times.length === 0) return "none";
  if (times.some((time) => !TIME_OF_DAY.test(time))) return "time";
  if (new Set(times).size !== times.length) return "twice";
  return null;
}

/** The times the way the hub keeps them, earliest first. */
export function sortedTimes(times: readonly string[]): string[] {
  return [...times].sort();
}

export function digestTimesChanged(settings: NotificationSettings, times: readonly string[]): boolean {
  const held = settings.digest_times ?? [];
  const next = sortedTimes(times);
  return next.length !== held.length || next.some((time, at) => time !== held[at]);
}

/** A time to add after the last one: the hour after it, or NEW_DIGEST_TIME when that wraps past midnight. */
export function nextDigestTime(times: readonly string[]): string {
  const last = [...times].filter((time) => TIME_OF_DAY.test(time)).sort().at(-1);
  if (!last) return NEW_DIGEST_TIME;
  const hour = Number(last.slice(0, 2)) + 1;
  const candidate = `${String(hour).padStart(2, "0")}${last.slice(2)}`;
  return hour > 23 || times.includes(candidate) ? NEW_DIGEST_TIME : candidate;
}

// Quiet channels, projects

/** The channels the quiet hours may hold: push, then each chat channel the member linked. */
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
