"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useWriteFailure } from "@/components/feedback/notice";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { type ProjectNotificationDefaults, notificationDefaultsQuery, notificationKeys, putNotificationDefaults } from "@/lib/notification-queries";
import { projectQuery } from "@/lib/queries";

import { channelTierChoice, kindTable } from "./channel-model";
import { type CellWrite, KindTableView, useChannelName } from "./channels-card";
import { DEFAULT_CHOICE } from "./model";
import { SettingsCard } from "./parts";
import { useKindName } from "./tiers-card";

function useDefaultsWrite(project: string) {
  const t = useTranslations("notificationDefaults");
  const tier = useTranslations("notifications.channels.tier");
  const queryClient = useQueryClient();
  const failure = useWriteFailure();
  const kindName = useKindName();
  const channelName = useChannelName();
  const done = (saved: ProjectNotificationDefaults) => queryClient.setQueryData(notificationKeys.defaults(project), saved);
  const settled = () => queryClient.invalidateQueries({ queryKey: notificationKeys.defaults(project) });
  const write = useMutation({
    mutationFn: ({ column, kind, tier: value }: CellWrite) => putNotificationDefaults(browserApi(), project, [channelTierChoice(column, kind, value)]),
    onSuccess: (saved, { column, kind, tier: value }) => {
      done(saved);
      notify({ tone: "success", text: t("saved", { channel: channelName(column), kind: kindName(kind), tier: tier(value) }) });
    },
    onError: (error, { column, kind }) => notifyFailure(t("failed", { channel: channelName(column), kind: kindName(kind) }), failure(error)),
    onSettled: settled,
  });
  const reset = useMutation({
    mutationFn: (defaults: ProjectNotificationDefaults) =>
      putNotificationDefaults(
        browserApi(),
        project,
        defaults.channel_tiers.filter((row) => row.chosen).map((row) => channelTierChoice(row.channel, row.kind, DEFAULT_CHOICE)),
      ),
    onSuccess: (saved) => {
      done(saved);
      notify({ tone: "success", text: t("resetDone") });
    },
    onError: (error) => notifyFailure(t("resetFailed"), failure(error)),
    onSettled: settled,
  });
  return {
    write: (value: CellWrite) => write.mutate(value),
    pending: write.isPending ? write.variables : undefined,
    reset: (defaults: ProjectNotificationDefaults) => reset.mutate(defaults),
    resetting: reset.isPending,
  };
}

function Defaults({ project, defaults, canEdit }: { project: string; defaults: ProjectNotificationDefaults; canEdit: boolean }) {
  const t = useTranslations("notificationDefaults");
  const write = useDefaultsWrite(project);
  const table = kindTable(defaults.channel_tiers, null);
  if (table.columns.length === 0) {
    return (
      <p className="rounded-md border bg-card px-4 py-6 text-sm text-muted-foreground" data-testid="defaults-empty">
        {t("empty")}
      </p>
    );
  }
  const chosen = defaults.channel_tiers.some((row) => row.chosen);
  return (
    <SettingsCard
      title={t("table")}
      testId="defaults"
      className="max-w-5xl"
      action={
        canEdit ? (
          <Button type="button" variant="ghost" size="sm" disabled={!chosen || write.resetting} onClick={() => write.reset(defaults)} data-testid="defaults-reset">
            {t("reset")}
          </Button>
        ) : null
      }
    >
      <p className="border-b px-4 py-2.5 text-[13px] leading-[18px] text-pretty text-muted-foreground">{t("legend")}</p>
      <KindTableView table={table} counts={false} fold pending={write.pending} disabled={!canEdit} onChange={write.write} testId="defaults-table" />
    </SettingsCard>
  );
}

function Skeletons() {
  return (
    <div className="flex max-w-5xl flex-col gap-6">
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
 * each kind of notification has on each chat channel for the members of the project who chose none, as the table of
 * the member's settings without push (push keeps the hub's defaults). Every member reads them; an admin of the project
 * (a hub admin without a grant too) changes them, each change at once, and Back to suggested drops every choice of the
 * project. The settings of a member who chose a tier keep it.
 */
export function NotificationDefaultsPage({ project, initialError }: { project: string; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("notificationDefaults");
  const state = useHubQuery(notificationDefaultsQuery(browserApi, project), initialError);
  const projectState = useQuery(projectQuery(browserApi, project));
  const role = projectState.data?.role;
  // The role is unknown until the project is read: the cells stay shut then, and for a reader or a writer.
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
