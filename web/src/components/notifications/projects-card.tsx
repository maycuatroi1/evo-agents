"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useId } from "react";

import { projectHref } from "@/components/shell/nav";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import type { NotificationSettings } from "@/lib/notification-queries";

import { projectBody } from "./channel-model";
import { SettingsCard } from "./parts";
import { SwitchRow } from "./privacy-card";
import { useSettingsWrite } from "./use-settings-write";

type Watch = NotificationSettings["watch"];
const WATCHES = ["mine", "all"] as const satisfies readonly Watch[];

/** Whether the notifications that reach the member only as a watcher of the work (not theirs to do) go to the channels. */
function WatchRow({ watch }: { watch: Watch }) {
  const t = useTranslations("notifications.watch");
  const id = useId();
  const write = useSettingsWrite<Watch>({
    body: (value) => ({ watch: value }),
    saved: (value) => t("saved", { watch: t(`choice.${value}`) }),
    failed: () => t("failed"),
  });
  return (
    <div className="flex min-w-0 flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:gap-4" data-testid="watch">
      <label htmlFor={id} className="min-w-0 flex-1 text-sm leading-5 font-medium text-pretty text-foreground">
        {t("label")}
      </label>
      <NativeSelect
        id={id}
        value={write.pending ?? watch}
        onChange={(event) => write.write(event.target.value as Watch)}
        aria-busy={write.busy || undefined}
        className="w-full sm:w-52 sm:shrink-0"
        data-testid="watch-select"
      >
        {WATCHES.map((value) => (
          <NativeSelectOption key={value} value={value}>
            {t(`choice.${value}`)}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </div>
  );
}

/**
 * What reaches the member's chat channels (docs/notifications.md, Channels): whether notices of work they only watch
 * go there, whether notices about one piece of work go out as one message (they then wait up to 10 minutes), and one
 * switch for each project they hold a grant on, each with a link to the project's defaults. The Inbox keeps everything
 * either way. A change applies at once.
 */
export function ProjectsCard({ settings, className }: { settings: NotificationSettings; className?: string }) {
  const t = useTranslations("notifications.projects");
  const digest = useTranslations("notifications.digest");
  const write = useSettingsWrite<{ project: string; on: boolean }>({
    body: ({ project, on }) => projectBody(project, on),
    saved: ({ project, on }) => t(on ? "on" : "off", { project }),
    failed: ({ project }) => t("failed", { project }),
  });
  const coalesce = useSettingsWrite<boolean>({
    body: (on) => ({ coalesce: on }),
    saved: (on) => (on ? digest("coalesceOn") : digest("coalesceOff")),
    failed: () => digest("failed"),
  });
  const projects = settings.channel_projects ?? [];
  return (
    <SettingsCard title={t("title")} testId="projects-card" className={className}>
      <WatchRow watch={settings.watch} />
      <div className="border-t">
        <SwitchRow
          label={digest("coalesce")}
          hint={digest("coalesceWait")}
          checked={coalesce.busy ? Boolean(coalesce.pending) : settings.coalesce}
          busy={coalesce.busy}
          onChange={(on) => coalesce.write(on)}
          testId="digest-coalesce"
        />
      </div>
      <p className="border-t px-4 pt-3 text-sm font-medium text-foreground">{t("list")}</p>
      <ul aria-label={t("list")}>
        {projects.map((row) => (
          <li key={row.project} className="flex items-center justify-between gap-3 border-t first:border-t-0" data-testid="channel-project" data-project={row.project}>
            <div className="flex min-w-0 flex-1 flex-col">
              <SwitchRow
                label={row.project}
                checked={write.pending?.project === row.project ? write.pending.on : row.on}
                busy={write.pending?.project === row.project}
                onChange={(on) => write.write({ project: row.project, on })}
                testId={`channel-project-${row.project}`}
              />
            </div>
            <Link href={projectHref(row.project, "notifications")} className="shrink-0 pr-4 text-[13px] text-primary underline-offset-2 hover:underline" data-testid="channel-project-defaults">
              {t("defaults")}
            </Link>
          </li>
        ))}
      </ul>
    </SettingsCard>
  );
}
