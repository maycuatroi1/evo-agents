import type { ChannelProject, ChannelTier, ChannelTierChoice, ChannelTierValue, NoticeKindCount, NotificationSettings, NotificationSettingsIn } from "@/lib/notification-queries";

import { DEFAULT_CHOICE, FIRST_KINDS, TIME_OF_DAY } from "./model";

/**
 * The pure parts of the chat channels' settings (docs/notifications.md, Channels): the tier of each kind of
 * notification on each chat channel, grouped as the hub suggests them, the digest times a member edits as a list, and
 * the bodies the page PUTs.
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

export function choiceOfChannel(row: ChannelTier): ChannelChoice {
  return row.chosen ? row.tier : DEFAULT_CHOICE;
}

/** How many notifications of a kind the member got in the last 10 days. */
export function countOf(counts: readonly NoticeKindCount[], kind: string): number {
  return counts.find((row) => row.kind === kind)?.count ?? 0;
}

export type TierGroup = { tier: ChannelTierValue; rows: ChannelTier[] };

/**
 * The rows of one channel as the page lists them: in a group for each tier the hub suggests (now, then digest, then
 * off), the kinds the page names first, then the most frequent of the last 10 days, then by name. A group without a
 * row is left out.
 */
export function tierGroupsOf(tiers: readonly ChannelTier[], channel: string, counts: readonly NoticeKindCount[]): TierGroup[] {
  const first = (kind: string) => {
    const at = (FIRST_KINDS as readonly string[]).indexOf(kind);
    return at < 0 ? FIRST_KINDS.length : at;
  };
  const rows = tiers.filter((row) => row.channel === channel);
  return CHANNEL_TIER_VALUES.map((tier) => ({
    tier,
    rows: rows
      .filter((row) => row.suggested === tier)
      .sort((a, b) => first(a.kind) - first(b.kind) || countOf(counts, b.kind) - countOf(counts, a.kind) || a.kind.localeCompare(b.kind)),
  })).filter((group) => group.rows.length > 0);
}

/** The choice that sets one kind on one channel, or puts it back to the suggested tier. */
export function channelTierChoice(channel: string, kind: string, choice: ChannelChoice): ChannelTierChoice {
  return { channel, kind, tier: choice === DEFAULT_CHOICE ? null : choice };
}

export function channelTierBody(channel: string, kind: string, choice: ChannelChoice): NotificationSettingsIn {
  return { channel_tiers: [channelTierChoice(channel, kind, choice)] };
}

/** The kinds a member chose on a channel, which "Back to suggested" resets all at once. */
export function chosenOn(tiers: readonly ChannelTier[], channel: string): ChannelTier[] {
  return tiers.filter((row) => row.channel === channel && row.chosen);
}

export function resetBody(channel: string, rows: readonly ChannelTier[]): NotificationSettingsIn {
  return { channel_tiers: rows.map((row) => channelTierChoice(channel, row.kind, DEFAULT_CHOICE)) };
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
export const PUSH_CHANNEL = "push";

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
