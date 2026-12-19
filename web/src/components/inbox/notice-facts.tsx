"use client";

import { GitBranch, GitCommitHorizontal } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";

import { COMMITS_SHOWN, machineFacts, noticeFacts, pluginFacts, shortCommit } from "./model";
import type { Notification } from "./queries";

export function BranchFacts({ notification }: { notification: Notification }) {
  const t = useTranslations("inbox.item");
  const facts = noticeFacts(notification.details);
  const [all, setAll] = useState(false);
  if (!facts.repo && !facts.branch && facts.commits.length === 0) return null;
  const shown = all ? facts.commits : facts.commits.slice(0, COMMITS_SHOWN);
  const more = facts.commits.length - shown.length;
  return (
    <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs" data-testid="notice-facts">
      {facts.repo ? (
        <>
          <dt className="text-muted-foreground">{t("repo")}</dt>
          <dd className="font-mono [overflow-wrap:anywhere]" data-testid="notice-repo">
            {facts.repo}
          </dd>
        </>
      ) : null}
      {facts.branch ? (
        <>
          <dt className="text-muted-foreground">{t("branch")}</dt>
          <dd className="flex min-w-0 items-center gap-1 font-mono [overflow-wrap:anywhere]" data-testid="notice-branch">
            <GitBranch className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
            {facts.branch}
          </dd>
        </>
      ) : null}
      {facts.commits.length > 0 ? (
        <>
          <dt className="text-muted-foreground">{t("commits", { count: facts.commits.length })}</dt>
          <dd className="min-w-0">
            <ul className="flex flex-wrap items-center gap-1.5" data-testid="notice-commits">
              {shown.map((sha) => (
                <li key={sha} className="inline-flex h-5 items-center gap-1 rounded-xs bg-surface-sunken px-1.5 font-mono text-muted-foreground" data-sha={sha}>
                  <GitCommitHorizontal className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
                  <span title={sha}>{shortCommit(sha)}</span>
                  <span className="sr-only">{t("commitFull", { sha })}</span>
                </li>
              ))}
              {more > 0 || all ? (
                <li>
                  <Button type="button" variant="link" size="sm" className="h-auto px-0 text-xs" aria-expanded={all} onClick={() => setAll(!all)} data-testid="notice-commits-toggle">
                    {all ? t("fewerCommits") : t("moreCommits", { count: more })}
                  </Button>
                </li>
              ) : null}
            </ul>
          </dd>
        </>
      ) : null}
    </dl>
  );
}

export function PluginNoticeFacts({ notification }: { notification: Notification }) {
  const t = useTranslations("inbox.item");
  const { plugin, topic } = pluginFacts(notification.details);
  if (!plugin && !topic) return null;
  return (
    <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs" data-testid="notice-plugin-facts">
      {plugin ? (
        <>
          <dt className="text-muted-foreground">{t("plugin")}</dt>
          <dd className="font-mono [overflow-wrap:anywhere]" data-testid="notice-plugin">
            {plugin}
          </dd>
        </>
      ) : null}
      {topic ? (
        <>
          <dt className="text-muted-foreground">{t("topic")}</dt>
          <dd className="font-mono [overflow-wrap:anywhere]" data-testid="notice-topic">
            {topic}
          </dd>
        </>
      ) : null}
    </dl>
  );
}

export function MachineStoppedFacts({ notification }: { notification: Notification }) {
  const t = useTranslations("inbox.item.machine");
  const format = useFormatter();
  const facts = machineFacts(notification.details);
  if (!facts.state || !facts.hostname) return null;
  if (facts.state === "recovered") {
    return (
      <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]" data-testid="notice-machine-facts" data-state={facts.state}>
        {t("recovered", { host: facts.hostname, minutes: 60 })}
      </p>
    );
  }
  const disk =
    facts.freeGb === null || facts.reserveGb === null || facts.blockedWorkers === null || facts.liveWorkers === null
      ? ""
      : facts.blockedBy === "resume" && facts.resumeGb !== null
        ? t("no_runs_disk_resume", { free: facts.freeGb, reserve: facts.reserveGb, resume: facts.resumeGb })
        : t("no_runs_disk", { free: facts.freeGb, reserve: facts.reserveGb });
  const lead =
    facts.state !== "no_runs_disk"
      ? t("stopped", { host: facts.hostname, workers: facts.workers })
      : facts.blockedWorkers === null || facts.liveWorkers === null
        ? t("stoppedDiskLegacy", { host: facts.hostname })
        : facts.blockedWorkers > 0 && facts.blockedWorkers < facts.liveWorkers
          ? t("stoppedDisk", { host: facts.hostname, blocked: facts.blockedWorkers, total: facts.liveWorkers })
          : t("stopped", { host: facts.hostname, workers: facts.workers });
  const why =
    facts.state === "no_runs_disk"
      ? disk
      : facts.state === "held_memory"
        ? t("held_memory", { room: facts.roomMb ?? 0 })
        : facts.state === "quarantined"
          ? t("quarantined", {
              lost: facts.lostRuns ?? 0,
              until: facts.quarantinedUntil
                ? format.dateTime(new Date(facts.quarantinedUntil), { dateStyle: "medium", timeStyle: "short" })
                : "?",
            })
          : facts.lastHeartbeatAt
          ? t("offline", { since: format.dateTime(new Date(facts.lastHeartbeatAt), { dateStyle: "medium", timeStyle: "short" }) })
          : t("offlineNever");
  return (
    <p className="text-sm text-muted-foreground [overflow-wrap:anywhere]" data-testid="notice-machine-facts" data-state={facts.state}>
      {lead} {why}
    </p>
  );
}
