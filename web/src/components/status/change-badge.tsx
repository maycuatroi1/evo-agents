"use client";

import { CircleDashed, Gavel, GitMerge, GitPullRequest, GitPullRequestClosed, GitPullRequestCreate, Hourglass, Scale } from "lucide-react";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import type { components } from "@/lib/api/schema";

import { type StatusLook, StatusPill, type StatusPillProps } from "./status-badge";

export type ChangeStatus = components["schemas"]["Change"]["state"];

export const CHANGE_LOOKS = {
  planned: { tone: "neutral", icon: CircleDashed },
  pr_pending: { tone: "running", icon: GitPullRequestCreate },
  judge_pending: { tone: "review", icon: Hourglass },
  judging: { tone: "review", icon: Scale },
  judged: { tone: "review", icon: Gavel },
  merged: { tone: "success", icon: GitMerge },
  open: { tone: "attention", icon: GitPullRequest },
  closed: { tone: "outline", icon: GitPullRequestClosed },
} as const satisfies Record<ChangeStatus, StatusLook>;

export function ChangeBadge({ status, label, ...props }: StatusPillProps & { status: ChangeStatus; label?: ReactNode }) {
  const t = useTranslations("status.change");
  return (
    <StatusPill
      look={CHANGE_LOOKS[status]}
      label={label ?? t(status)}
      data-kind="change"
      data-status={status}
      data-testid="change-state"
      {...props}
    />
  );
}
