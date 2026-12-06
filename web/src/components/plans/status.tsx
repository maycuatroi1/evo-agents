"use client";

import { CircleMinus, Flag } from "lucide-react";
import { useTranslations } from "next-intl";

import { Tag } from "@/components/data/identifier";
import {
  LookIcon,
  OTHER_LOOK,
  OtherStatusBadge,
  STATUS_LOOKS,
  StatusBadge,
  StatusIcon,
  type StatusLook,
  useStatusText,
} from "@/components/status/status-badge";
import { REPO_STATUSES, type RepoStatus, type StepGroup } from "@/lib/plans";

export function stepLook(group: StepGroup): StatusLook {
  return group === "other" ? OTHER_LOOK : STATUS_LOOKS.step[group];
}

export function useStepStatusText() {
  const text = useStatusText("step");
  const t = useTranslations("status");
  return (group: StepGroup, raw: string | null = null) =>
    group === "other" ? t("other", { status: raw ?? "?" }) : text(group);
}

export function StepStatusBadge({
  group,
  raw = null,
  className,
  size,
  testId,
}: {
  group: StepGroup;
  raw?: string | null;
  className?: string;
  size?: "default" | "lg";
  testId?: string;
}) {
  const id = testId ? { "data-testid": testId } : {};
  return group === "other" ? (
    <OtherStatusBadge raw={raw} className={className} size={size} {...id} />
  ) : (
    <StatusBadge kind="step" status={group} className={className} size={size} {...id} />
  );
}

export function StepStatusIcon({ group, raw = null, className }: { group: StepGroup; raw?: string | null; className?: string }) {
  const label = useStepStatusText();
  return group === "other" ? (
    <LookIcon look={OTHER_LOOK} label={label(group, raw)} className={className} data-status="other" />
  ) : (
    <StatusIcon kind="step" status={group} className={className} />
  );
}

export function BlockingBadge({ blocking, showFalse = false }: { blocking: boolean | null; showFalse?: boolean }) {
  const t = useTranslations("plans.step");
  if (blocking !== true && !showFalse) return null;
  if (blocking === null) return <span className="text-sm text-muted-foreground">{t("blockingUnset")}</span>;
  return (
    <Tag data-blocking={blocking ? "true" : "false"}>
      {blocking ? <Flag aria-hidden="true" /> : <CircleMinus aria-hidden="true" />}
      {blocking ? t("blocking") : t("notBlocking")}
    </Tag>
  );
}

function isRepoStatus(status: string): status is RepoStatus {
  return (REPO_STATUSES as readonly string[]).includes(status);
}

export function RepoStatusBadge({ status }: { status: string | null }) {
  if (status === null) return <span className="text-muted-foreground">-</span>;
  return isRepoStatus(status) ? <StatusBadge kind="repo" status={status} /> : <OtherStatusBadge raw={status} />;
}
