"use client";

import { CornerDownRight } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { type Run, runHref } from "./queries";

/**
 * The timeline's lines that tie a run to its follow-up (`runs.service.follow_ups`): on a finished run, "Sent follow-up
 * to run #N"; on the follow-up, "Follow-up of run #M", in its session or started fresh. Each links the other run.
 */
export function FollowUpLines({ run }: { run: Pick<Run, "project" | "resume_of_run_id" | "follow_up" | "follow_up_run_id"> }) {
  const t = useTranslations("runs.detail.followUp");
  const lines: { id: number; text: string; testId: string }[] = [];
  if (run.follow_up && run.resume_of_run_id) {
    const id = run.resume_of_run_id;
    lines.push({ id, text: t(run.follow_up === "reopened" ? "ofRunReopened" : "ofRunFresh", { id }), testId: "run-follow-up-of" });
  }
  if (run.follow_up_run_id) {
    const id = run.follow_up_run_id;
    lines.push({ id, text: t("sentTo", { id }), testId: "run-follow-up-to" });
  }
  if (!lines.length) return null;
  return (
    <ul aria-label={t("linesLabel")} className="flex flex-col gap-1.5">
      {lines.map((line) => (
        <li key={line.testId} className="flex items-center gap-2 text-sm text-muted-foreground" data-testid={line.testId}>
          <CornerDownRight className="size-4 shrink-0" aria-hidden="true" />
          <Link href={runHref(run.project, line.id)} className="font-medium text-brand underline-offset-4 hover:underline">
            {line.text}
          </Link>
        </li>
      ))}
    </ul>
  );
}
