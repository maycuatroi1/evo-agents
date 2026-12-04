"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { useTranslations } from "next-intl";
import { useId, useState } from "react";

import { InlineError, useWriteFailure, type WriteFailure } from "@/components/feedback/notice";
import { notify } from "@/components/feedback/toast";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { browserApi } from "@/lib/api/browser";
import { type NotificationSettings, notificationKeys, putNotificationSettings } from "@/lib/notification-queries";

import { digestProblem, digestTimesChanged, MAX_DIGEST_TIMES, nextDigestTime, PUSH_CHANNEL, quietChannelChoices, sortedTimes, toggled } from "./channel-model";
import { useChannelName } from "./channels-card";
import { SettingsCard } from "./parts";
import { SwitchRow } from "./privacy-card";
import { useSettingsWrite } from "./use-settings-write";

/**
 * The times a chat channel gets its digest, as a list the member edits and saves together: each time one input, an
 * add button up to the hub's limit, a remove button on each (never the last). The hub keeps them earliest first.
 */
function DigestTimes({ settings }: { settings: NotificationSettings }) {
  const t = useTranslations("notifications.digest");
  const ids = useId();
  const queryClient = useQueryClient();
  const failure = useWriteFailure();
  const [edited, setEdited] = useState<string[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [error, setError] = useState<WriteFailure | null>(null);
  const times = edited ?? settings.digest_times ?? [];
  const changed = edited !== null && digestTimesChanged(settings, edited);
  const save = useMutation({
    mutationFn: (value: string[]) => putNotificationSettings(browserApi(), { digest_times: sortedTimes(value) }),
    onSuccess: (saved) => {
      queryClient.setQueryData(notificationKeys.settings, saved);
      setEdited(null);
      notify({ tone: "success", text: t("saved") });
    },
    onError: (caught) => setError(failure(caught, { 422: t("refused") })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: notificationKeys.settings }),
  });
  const set = (next: string[]) => {
    setEdited(next);
    setProblem(null);
  };
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    const found = digestProblem(times);
    setProblem(found);
    if (found) return;
    save.mutate(times);
  };
  return (
    <form className="flex flex-col gap-3 px-4 py-4" onSubmit={submit} noValidate aria-label={t("times")} data-testid="digest-times-form">
      <p className="text-sm font-medium text-foreground">{t("times")}</p>
      <ul className="flex flex-wrap gap-2" aria-label={t("times")}>
        {times.map((time, at) => (
          <li key={at} className="flex items-center gap-1" data-testid="digest-time">
            <Label htmlFor={`${ids}-${at}`} className="sr-only">
              {t("timeN", { n: at + 1 })}
            </Label>
            <Input
              id={`${ids}-${at}`}
              type="time"
              step={60}
              value={time}
              onChange={(event) => set(times.map((value, index) => (index === at ? event.target.value : value)))}
              aria-invalid={problem ? true : undefined}
              className="w-28 tabular-nums"
              data-testid="digest-time-input"
            />
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              disabled={times.length <= 1}
              aria-label={t("remove", { time })}
              onClick={() => set(times.filter((_, index) => index !== at))}
              data-testid="digest-time-remove"
            >
              <X aria-hidden="true" />
            </Button>
          </li>
        ))}
        <li>
          <Button type="button" variant="outline" disabled={times.length >= MAX_DIGEST_TIMES} onClick={() => set([...times, nextDigestTime(times)])} data-testid="digest-time-add">
            <Plus aria-hidden="true" />
            {t("add")}
          </Button>
        </li>
      </ul>
      {problem ? (
        <p className="text-xs font-medium text-danger" data-testid="digest-problem">
          {t(`problem.${problem as "time"}`)}
        </p>
      ) : null}
      {error ? <InlineError text={error.text} detail={error.detail} requestId={error.requestId} /> : null}
      {edited !== null ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button
            type="button"
            variant="outline"
            disabled={save.isPending}
            onClick={() => {
              setEdited(null);
              setProblem(null);
              setError(null);
            }}
            data-testid="digest-discard"
          >
            {t("discard")}
          </Button>
          <Button type="submit" busy={save.isPending} disabled={!changed} data-testid="digest-save">
            {save.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      ) : null}
    </form>
  );
}

/**
 * When the chat channels send (docs/notifications.md, Digests): the times of the digest, whether a weekend gets none,
 * whether notices about one piece of work go out as one message (they then wait up to 10 minutes), and which channels
 * the quiet hours hold. The switches apply at once; the times save together.
 */
export function DigestCard({ settings, className }: { settings: NotificationSettings; className?: string }) {
  const t = useTranslations("notifications.digest");
  const channelName = useChannelName();
  const weekend = useSettingsWrite<boolean>({
    body: (skip) => ({ digest_skip_weekend: skip }),
    saved: (skip) => (skip ? t("weekendSkipped") : t("weekendSent")),
    failed: () => t("failed"),
  });
  const coalesce = useSettingsWrite<boolean>({
    body: (on) => ({ coalesce: on }),
    saved: (on) => (on ? t("coalesceOn") : t("coalesceOff")),
    failed: () => t("failed"),
  });
  const quiet = useSettingsWrite<{ channel: string; on: boolean }>({
    body: ({ channel, on }) => ({ quiet_channels: toggled(settings.quiet_channels ?? [], channel, on) }),
    saved: ({ channel, on }) => t(on ? "quietOn" : "quietOff", { channel: channel === PUSH_CHANNEL ? t("push") : channelName(channel) }),
    failed: () => t("failed"),
  });
  const channels = quietChannelChoices(settings.channel_tiers ?? []);
  const held = settings.quiet_channels ?? [];
  return (
    <SettingsCard title={t("title")} testId="digest-card" className={className}>
      <DigestTimes settings={settings} />
      <SwitchRow
        label={t("skipWeekend")}
        checked={weekend.busy ? Boolean(weekend.pending) : settings.digest_skip_weekend}
        busy={weekend.busy}
        onChange={(skip) => weekend.write(skip)}
        testId="digest-weekend"
      />
      <SwitchRow
        label={t("coalesce")}
        hint={t("coalesceWait")}
        checked={coalesce.busy ? Boolean(coalesce.pending) : settings.coalesce}
        busy={coalesce.busy}
        onChange={(on) => coalesce.write(on)}
        testId="digest-coalesce"
      />
      <fieldset className="m-0 min-w-0 border-0 border-t p-0" data-testid="quiet-channels">
        <legend className="sr-only">{t("quietChannels")}</legend>
        <p className="px-4 pt-3 text-sm font-medium text-foreground">{t("quietChannels")}</p>
        {channels.map((channel) => (
          <SwitchRow
            key={channel}
            label={channel === PUSH_CHANNEL ? t("push") : channelName(channel)}
            checked={quiet.pending?.channel === channel ? quiet.pending.on : held.includes(channel)}
            busy={quiet.pending?.channel === channel}
            onChange={(on) => quiet.write({ channel, on })}
            testId={`quiet-${channel}`}
          />
        ))}
      </fieldset>
    </SettingsCard>
  );
}
