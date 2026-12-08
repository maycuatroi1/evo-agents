"use client";

import { BellRing, ChevronDown, MessageCircle } from "lucide-react";
import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { ChannelTierValue, ChatChannel, NotificationSettings } from "@/lib/notification-queries";
import { cn } from "@/lib/utils";

import { CHANNEL_TIER_VALUES, cellBody, type Impact, impactOf, type KindTable, kindTable, PUSH_CHANNEL, resetBody, shownAtFirst, type TierCell, withPending } from "./channel-model";
import { SettingsCard } from "./parts";
import { useKindName } from "./tiers-card";
import { useSettingsWrite } from "./use-settings-write";

export function useChannelName(channels: readonly ChatChannel[] = []) {
  const t = useTranslations("notifications.channels.name");
  return (channel: string) => (t.has(channel as never) ? t(channel as never) : (channels.find((info) => info.kind === channel)?.title ?? channel));
}

export function ChannelMark({ channel, channels, className }: { channel: string; channels: readonly ChatChannel[]; className?: string }) {
  const icon = channels.find((info) => info.kind === channel)?.icon;
  if (icon) {
    // eslint-disable-next-line @next/next/no-img-element -- a data URI the channel's plugin gives, nothing to optimize
    return <img src={icon} alt="" aria-hidden="true" className={cn("size-4 shrink-0 rounded-sm object-contain", className)} data-testid="channel-logo" />;
  }
  const Icon = channel === PUSH_CHANNEL ? BellRing : MessageCircle;
  return <Icon className={cn("size-4 shrink-0 text-muted-foreground", className)} aria-hidden="true" />;
}

export function TierCellControl({
  label,
  cell,
  busy,
  disabled = false,
  onChange,
}: {
  label: string;
  cell: TierCell;
  busy: boolean;
  disabled?: boolean;
  onChange: (tier: ChannelTierValue) => void;
}) {
  const t = useTranslations("notifications.channels.tier");
  return (
    <div
      role="group"
      aria-label={label}
      aria-busy={busy || undefined}
      className={cn("inline-flex w-fit gap-0.5 rounded-sm border bg-muted p-0.5", disabled && "opacity-60")}
      data-testid="tier-cell"
      data-tier={cell.tier}
      data-chosen={cell.chosen ? "true" : "false"}
    >
      {CHANNEL_TIER_VALUES.map((tier) => {
        const on = cell.tier === tier;
        return (
          <button
            key={tier}
            type="button"
            aria-pressed={on}
            disabled={disabled}
            onClick={() => {
              if (!on) onChange(tier);
            }}
            className={cn(
              "inline-flex h-6 items-center rounded-xs px-2.5 text-xs font-medium whitespace-nowrap transition-colors duration-fast ease-standard enabled:cursor-pointer disabled:cursor-not-allowed max-md:min-h-11",
              on && cell.chosen && "bg-primary text-primary-foreground",
              on && !cell.chosen && "bg-card text-foreground ring-1 ring-border-strong",
              !on && "text-muted-foreground enabled:hover:text-foreground",
            )}
            data-testid={`tier-cell-${tier}`}
          >
            {t(tier)}
          </button>
        );
      })}
    </div>
  );
}

export type CellWrite = { column: string; kind: string; tier: ChannelTierValue };

export function KindTableView({
  table,
  channels = [],
  counts,
  fold,
  pending,
  disabled = false,
  onChange,
  testId,
}: {
  table: KindTable;
  channels?: readonly ChatChannel[];
  counts: boolean;
  fold: boolean;
  pending: CellWrite | undefined;
  disabled?: boolean;
  onChange: (write: CellWrite) => void;
  testId: string;
}) {
  const t = useTranslations("notifications.channels");
  const ids = useId();
  const kindName = useKindName();
  const channelName = useChannelName(channels);
  const [all, setAll] = useState(false);
  const folded = fold && !all ? table.groups.reduce((sum, group) => sum + group.rows.filter((row) => !shownAtFirst(row)).length, 0) : 0;
  const width = 1 + (counts ? 1 : 0) + table.columns.length;
  return (
    <>
      <Table scrollLabel={t("tableLabel")} className="min-w-[640px]" data-testid={testId} id={`${ids}-table`}>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead scope="col" className="pl-4 text-xs text-muted-foreground">
              {t("kind")}
            </TableHead>
            {counts ? (
              <TableHead scope="col" className="w-20 text-right text-xs text-muted-foreground">
                {t("recentHead")}
              </TableHead>
            ) : null}
            {table.columns.map((column) => (
              <TableHead key={column} scope="col" className="w-48 px-3 text-xs" data-testid="tier-column" data-channel={column}>
                <span className="inline-flex items-center gap-1.5">
                  <ChannelMark channel={column} channels={channels} className="size-3.5" />
                  {channelName(column)}
                </span>
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        {table.groups.map((group) => {
          const rows = fold && !all ? group.rows.filter(shownAtFirst) : group.rows;
          if (rows.length === 0) return null;
          return (
            <TableBody key={group.tier} data-testid="kind-group" data-tier={group.tier}>
              <TableRow className="bg-muted/40 hover:bg-muted/40">
                <TableHead scope="colgroup" colSpan={width} className="h-8 pl-4 text-xs font-semibold text-muted-foreground">
                  {t(`group.${group.tier}`)}
                </TableHead>
              </TableRow>
              {rows.map((row) => (
                <TableRow key={row.kind} className="hover:bg-transparent" data-testid="kind-row" data-kind={row.kind}>
                  <TableHead scope="row" className="min-w-56 py-2 pl-4 text-sm leading-5 font-normal whitespace-normal text-pretty">
                    {kindName(row.kind)}
                  </TableHead>
                  {counts ? (
                    <TableCell className="text-right text-sm text-muted-foreground tabular-nums" data-testid="kind-count">
                      {row.count}
                    </TableCell>
                  ) : null}
                  {table.columns.map((column) => {
                    const cell = row.cells[column];
                    const sending = pending?.column === column && pending.kind === row.kind ? pending.tier : null;
                    return (
                      <TableCell key={column} className="px-3" data-channel={column}>
                        {cell ? (
                          <TierCellControl
                            label={t("cellLabel", { kind: kindName(row.kind), channel: channelName(column) })}
                            cell={withPending(cell, sending)}
                            busy={sending !== null}
                            disabled={disabled}
                            onChange={(tier) => onChange({ column, kind: row.kind, tier })}
                          />
                        ) : (
                          <span className="text-xs text-fg-subtle" data-testid="tier-cell-none">
                            {t("never")}
                          </span>
                        )}
                      </TableCell>
                    );
                  })}
                </TableRow>
              ))}
            </TableBody>
          );
        })}
      </Table>
      {fold && (folded > 0 || all) ? (
        <div className="border-t px-2 py-1.5">
          <Button type="button" variant="ghost" size="sm" aria-expanded={all} aria-controls={`${ids}-table`} onClick={() => setAll(!all)} data-testid="kinds-more">
            <ChevronDown className={cn("transition-transform duration-base motion-reduce:transition-none", all && "rotate-180")} aria-hidden="true" />
            {all ? t("fewer") : t("more", { count: folded })}
          </Button>
        </div>
      ) : null}
    </>
  );
}

function ChannelImpact({
  channel,
  channels,
  impact,
  state,
}: {
  channel: string;
  channels: readonly ChatChannel[];
  impact: Impact;
  state: { text: string; linked: boolean } | null;
}) {
  const t = useTranslations("notifications.channels");
  const channelName = useChannelName(channels);
  return (
    <li className="flex min-w-0 flex-col gap-2 rounded-md border bg-card px-4 py-3 shadow-raised" data-testid="channel-card" data-channel={channel}>
      <div className="flex min-w-0 items-center gap-2">
        <ChannelMark channel={channel} channels={channels} />
        <h3 className="min-w-0 flex-1 truncate text-sm font-semibold text-foreground">{channelName(channel)}</h3>
        {state ? (
          <Badge variant={state.linked ? "success" : "secondary"} data-testid="channel-state">
            {state.text}
          </Badge>
        ) : null}
      </div>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] leading-[18px] text-muted-foreground" aria-label={t("impact.title")}>
        {CHANNEL_TIER_VALUES.map((tier) => (
          <li key={tier} data-testid="impact" data-tier={tier}>
            {t.rich(`impact.${tier}`, {
              count: impact[tier],
              strong: (chunks) => <strong className="font-semibold text-foreground tabular-nums">{chunks}</strong>,
            })}
          </li>
        ))}
      </ul>
    </li>
  );
}

export function ChannelCards({ settings, devices }: { settings: NotificationSettings; devices: number | null }) {
  const t = useTranslations("notifications.channels");
  const table = kindTable(settings.channel_tiers ?? [], settings.tiers, settings.recent_counts ?? []);
  const impact = impactOf(table);
  return (
    <section aria-label={t("impact.title")} className="flex min-w-0 flex-col gap-2" data-testid="channel-cards">
      <p className="text-[13px] font-medium text-muted-foreground">{t("impact.title")}</p>
      <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {table.columns.map((column) => (
          <ChannelImpact
            key={column}
            channel={column}
            channels={settings.channels ?? []}
            impact={impact[column]}
            state={column !== PUSH_CHANNEL ? { text: t("linked"), linked: true } : devices === null ? null : { text: t("devices", { count: devices }), linked: devices > 0 }}
          />
        ))}
      </ul>
    </section>
  );
}

function useCellWrite(channels: readonly ChatChannel[]) {
  const t = useTranslations("notifications.channels");
  const kindName = useKindName();
  const channelName = useChannelName(channels);
  return useSettingsWrite<CellWrite>({
    body: ({ column, kind, tier }) => cellBody(column, kind, tier),
    saved: ({ column, kind, tier }) => t("saved", { channel: channelName(column), kind: kindName(kind), tier: t(`tier.${tier}`) }),
    failed: ({ column, kind }) => t("failed", { channel: channelName(column), kind: kindName(kind) }),
  });
}

export function ChannelsCard({ settings, className }: { settings: NotificationSettings; className?: string }) {
  const t = useTranslations("notifications.channels");
  const channels = settings.channels ?? [];
  const write = useCellWrite(channels);
  const reset = useSettingsWrite<null>({
    body: () => resetBody(kindTable(settings.channel_tiers ?? [], settings.tiers)) ?? {},
    saved: () => t("resetDone"),
    failed: () => t("resetFailed"),
  });
  const table = kindTable(settings.channel_tiers ?? [], settings.tiers, settings.recent_counts ?? []);
  if (table.columns.length <= 1) return null;
  return (
    <SettingsCard
      title={t("title")}
      testId="channels-card"
      className={className}
      action={
        <Button type="button" variant="ghost" size="sm" disabled={resetBody(table) === null || reset.busy} onClick={() => reset.write(null)} data-testid="channel-reset">
          {t("reset")}
        </Button>
      }
    >
      <p className="border-b px-4 py-2.5 text-[13px] leading-[18px] text-pretty text-muted-foreground">{t("legend")}</p>
      <KindTableView table={table} channels={channels} counts fold pending={write.pending} onChange={write.write} testId="kind-table" />
    </SettingsCard>
  );
}
