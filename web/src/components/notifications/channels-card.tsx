"use client";

import { useTranslations } from "next-intl";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import type { ChannelTier, NotificationSettings } from "@/lib/notification-queries";

import { type ChannelChoice, CHANNEL_TIER_VALUES, channelsOf, channelTierBody, choiceOfChannel, chosenOn, countOf, resetBody, tierGroupsOf } from "./channel-model";
import { DEFAULT_CHOICE } from "./model";
import { SettingsCard } from "./parts";
import { useKindName } from "./tiers-card";
import { useSettingsWrite } from "./use-settings-write";

/** A chat channel's name: the ones this web knows in words, any other (a core plugin's channel) as the hub names it. */
export function useChannelName() {
  const t = useTranslations("notifications.channels.name");
  return (channel: string) => (t.has(channel as never) ? t(channel as never) : channel);
}

/**
 * One kind of notification on one chat channel: its name, how many the member got in the last 10 days, and a select of
 * the three tiers beside the suggested one. Used by the member's channels and by a project's defaults.
 */
export function ChannelTierRow({
  row,
  count,
  value,
  busy,
  disabled = false,
  onChange,
}: {
  row: ChannelTier;
  count?: number;
  value: ChannelChoice;
  busy: boolean;
  disabled?: boolean;
  onChange: (choice: ChannelChoice) => void;
}) {
  const t = useTranslations("notifications.channels");
  const id = useId();
  const kindName = useKindName();
  return (
    <li className="flex min-w-0 flex-col gap-2 border-t px-4 py-3 first:border-t-0 sm:flex-row sm:items-center sm:gap-4" data-testid="channel-tier" data-channel={row.channel} data-kind={row.kind} data-tier={row.tier} data-chosen={row.chosen ? "true" : "false"}>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <label htmlFor={id} className="text-sm leading-5 font-medium text-pretty text-foreground">
          {kindName(row.kind)}
        </label>
        {count !== undefined && count > 0 ? (
          <span className="text-xs leading-4 text-fg-subtle tabular-nums" data-testid="channel-tier-count">
            {t("recent", { count })}
          </span>
        ) : null}
      </div>
      <NativeSelect
        id={id}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value as ChannelChoice)}
        aria-busy={busy || undefined}
        className="w-full sm:w-52 sm:shrink-0"
        data-testid="channel-tier-select"
      >
        <NativeSelectOption value={DEFAULT_CHOICE}>{t("choice.default", { tier: t(`choice.${row.suggested}`) })}</NativeSelectOption>
        {CHANNEL_TIER_VALUES.map((tier) => (
          <NativeSelectOption key={tier} value={tier}>
            {t(`choice.${tier}`)}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </li>
  );
}

type TierWrite = { channel: string; kind: string; choice: ChannelChoice };

/** A channel of the member: its kinds in groups by the tier the hub suggests, and a button that drops every choice. */
function ChannelSection({ channel, settings, write, reset }: { channel: string; settings: NotificationSettings; write: ReturnType<typeof useTierWrite>; reset: ReturnType<typeof useResetWrite> }) {
  const t = useTranslations("notifications.channels");
  const channelName = useChannelName();
  const tiers = settings.channel_tiers ?? [];
  const groups = tierGroupsOf(tiers, channel, settings.recent_counts ?? []);
  const chosen = chosenOn(tiers, channel);
  const name = channelName(channel);
  return (
    <section aria-label={name} className="border-t first:border-t-0" data-testid="channel-section" data-channel={channel}>
      <div className="flex min-h-11 items-center gap-2 bg-muted/40 px-4 py-1.5">
        <h3 className="text-sm font-semibold text-foreground">{name}</h3>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="ml-auto"
          disabled={chosen.length === 0 || reset.busy}
          onClick={() => reset.write({ channel, rows: chosen })}
          data-testid="channel-reset"
        >
          {t("reset")}
        </Button>
      </div>
      {groups.map((group) => (
        <div key={group.tier} data-testid="channel-group" data-tier={group.tier}>
          <p className="border-t px-4 pt-3 pb-1 text-xs font-medium text-muted-foreground">{t(`group.${group.tier}`, { count: group.rows.length })}</p>
          <ul aria-label={t(`group.${group.tier}`, { count: group.rows.length })}>
            {group.rows.map((row) => {
              const pending = write.pending?.channel === channel && write.pending.kind === row.kind ? write.pending.choice : null;
              return (
                <ChannelTierRow
                  key={row.kind}
                  row={row}
                  count={countOf(settings.recent_counts ?? [], row.kind)}
                  value={pending ?? choiceOfChannel(row)}
                  busy={pending !== null}
                  onChange={(choice) => write.write({ channel, kind: row.kind, choice })}
                />
              );
            })}
          </ul>
        </div>
      ))}
    </section>
  );
}

function useTierWrite() {
  const t = useTranslations("notifications.channels");
  const kindName = useKindName();
  const channelName = useChannelName();
  return useSettingsWrite<TierWrite>({
    body: ({ channel, kind, choice }) => channelTierBody(channel, kind, choice),
    saved: ({ channel, kind, choice }) =>
      t("saved", { channel: channelName(channel), kind: kindName(kind), tier: choice === DEFAULT_CHOICE ? t("back") : t(`choice.${choice}`) }),
    failed: ({ channel, kind }) => t("failed", { channel: channelName(channel), kind: kindName(kind) }),
  });
}

function useResetWrite() {
  const t = useTranslations("notifications.channels");
  const channelName = useChannelName();
  return useSettingsWrite<{ channel: string; rows: ChannelTier[] }>({
    body: ({ channel, rows }) => resetBody(channel, rows),
    saved: ({ channel }) => t("resetDone", { channel: channelName(channel) }),
    failed: ({ channel }) => t("resetFailed", { channel: channelName(channel) }),
  });
}

/**
 * The tier of each kind of notification on each chat channel the member linked (docs/notifications.md, Channels): Send
 * now, In the digest or Not sent there, the Inbox keeping every one. A kind nobody chose shows the tier the hub
 * suggests, which a project's defaults may change; the kinds sit in groups by that suggestion. A change applies at
 * once. Nothing shows for a member with no chat channel.
 */
export function ChannelsCard({ settings, className }: { settings: NotificationSettings; className?: string }) {
  const t = useTranslations("notifications.channels");
  const write = useTierWrite();
  const reset = useResetWrite();
  const channels = channelsOf(settings.channel_tiers ?? []);
  if (channels.length === 0) return null;
  return (
    <SettingsCard title={t("title")} testId="channels-card" className={className}>
      {channels.map((channel) => (
        <ChannelSection key={channel} channel={channel} settings={settings} write={write} reset={reset} />
      ))}
    </SettingsCard>
  );
}
