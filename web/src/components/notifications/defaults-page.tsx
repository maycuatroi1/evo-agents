"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useWriteFailure } from "@/components/feedback/notice";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { Skeleton } from "@/components/ui/skeleton";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { type ProjectNotificationDefaults, notificationDefaultsQuery, notificationKeys, putNotificationDefaults } from "@/lib/notification-queries";
import { projectQuery } from "@/lib/queries";

import { channelsOf, channelTierChoice, choiceOfChannel, tierGroupsOf, type ChannelChoice } from "./channel-model";
import { ChannelTierRow, useChannelName } from "./channels-card";
import { SettingsCard } from "./parts";
import { useKindName } from "./tiers-card";
import { DEFAULT_CHOICE } from "./model";

type Write = { channel: string; kind: string; choice: ChannelChoice };

function useDefaultsWrite(project: string) {
  const t = useTranslations("notificationDefaults");
  const queryClient = useQueryClient();
  const failure = useWriteFailure();
  const kindName = useKindName();
  const channelName = useChannelName();
  const write = useMutation({
    mutationFn: ({ channel, kind, choice }: Write) => putNotificationDefaults(browserApi(), project, [channelTierChoice(channel, kind, choice)]),
    onSuccess: (saved: ProjectNotificationDefaults, { channel, kind, choice }) => {
      queryClient.setQueryData(notificationKeys.defaults(project), saved);
      notify({ tone: "success", text: t("saved", { channel: channelName(channel), kind: kindName(kind), tier: choice === DEFAULT_CHOICE ? t("back") : t(`choice.${choice}`) }) });
    },
    onError: (error, { channel, kind }) => notifyFailure(t("failed", { channel: channelName(channel), kind: kindName(kind) }), failure(error)),
    onSettled: () => queryClient.invalidateQueries({ queryKey: notificationKeys.defaults(project) }),
  });
  return { write: (value: Write) => write.mutate(value), pending: write.isPending ? write.variables : undefined };
}

function Defaults({ project, defaults, canEdit }: { project: string; defaults: ProjectNotificationDefaults; canEdit: boolean }) {
  const t = useTranslations("notificationDefaults");
  const channelName = useChannelName();
  const write = useDefaultsWrite(project);
  const channels = channelsOf(defaults.channel_tiers);
  if (channels.length === 0) {
    return (
      <p className="rounded-md border bg-card px-4 py-6 text-sm text-muted-foreground" data-testid="defaults-empty">
        {t("empty")}
      </p>
    );
  }
  return (
    <div className="flex max-w-3xl flex-col gap-6" data-testid="defaults">
      {channels.map((channel) => (
        <SettingsCard key={channel} title={channelName(channel)} testId="defaults-channel">
          {tierGroupsOf(defaults.channel_tiers, channel, []).map((group) => (
            <div key={group.tier} data-testid="channel-group" data-tier={group.tier}>
              <p className="border-t px-4 pt-3 pb-1 text-xs font-medium text-muted-foreground first:border-t-0">{t(`group.${group.tier}`, { count: group.rows.length })}</p>
              <ul aria-label={t(`group.${group.tier}`, { count: group.rows.length })}>
                {group.rows.map((row) => {
                  const pending = write.pending?.channel === channel && write.pending.kind === row.kind ? write.pending.choice : null;
                  return (
                    <ChannelTierRow
                      key={row.kind}
                      row={row}
                      value={pending ?? choiceOfChannel(row)}
                      busy={pending !== null}
                      disabled={!canEdit}
                      onChange={(choice) => write.write({ channel, kind: row.kind, choice })}
                    />
                  );
                })}
              </ul>
            </div>
          ))}
        </SettingsCard>
      ))}
    </div>
  );
}

function Skeletons() {
  return (
    <div className="flex max-w-3xl flex-col gap-6">
      <div className="overflow-hidden rounded-md border bg-card shadow-raised">
        <div className="flex h-12 items-center border-b px-4">
          <Skeleton className="h-3.5 w-32 rounded-xs" />
        </div>
        <div className="flex flex-col gap-2 px-4 py-4">
          <Skeleton className="h-3.5 w-2/3 rounded-xs" />
          <Skeleton className="h-3 w-1/2 rounded-xs" />
        </div>
      </div>
    </div>
  );
}

/**
 * A project's notification defaults (`/p/{project}/notifications`, docs/notifications.md, Project defaults): the tier
 * each kind of notification has on each chat channel for the members of the project who chose none. Every member reads
 * them; an admin of the project (a hub admin without a grant too) changes them, each change at once. The settings of
 * a member who chose a tier keep it.
 */
export function NotificationDefaultsPage({ project, initialError }: { project: string; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("notificationDefaults");
  const state = useHubQuery(notificationDefaultsQuery(browserApi, project), initialError);
  const projectState = useQuery(projectQuery(browserApi, project));
  const role = projectState.data?.role;
  // The role is unknown until the project is read: a select stays shut then, and for a reader or a writer.
  const canEdit = projectState.isSuccess && (role === "admin" || role === null);
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <PageHeader title={t("title")} testId="defaults-header" />
      <QueryView state={state} loading={<Skeletons />}>
        {(defaults) => <Defaults project={project} defaults={defaults} canEdit={canEdit} />}
      </QueryView>
      {projectState.isSuccess && !canEdit ? (
        <p className="text-[13px] text-muted-foreground" data-testid="defaults-readonly">
          {t("adminsOnly")}
        </p>
      ) : null}
    </div>
  );
}
