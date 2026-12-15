"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { chatHref } from "@/lib/chats";
import type { WorkCard } from "@/lib/work";

import { useWaitingLine, useWorkTotals, WorkStatusPill } from "./work-look";

export function WorkRootCard({ work }: { work: WorkCard }) {
  const t = useTranslations("chats.work.root");
  const waitingLine = useWaitingLine();
  const totals = useWorkTotals();
  const id = useId();
  const done = work.status === "done";
  return (
    <div
      role="group"
      aria-labelledby={`${id}-title`}
      className="flex w-full max-w-[46rem] min-w-0 flex-col gap-2 rounded-md border bg-card px-3 py-2.5 shadow-raised"
      data-testid="work-root-card"
      data-status={work.status}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
        <h3 id={`${id}-title`} className="min-w-[8rem] flex-1 text-sm font-semibold [overflow-wrap:anywhere]">
          {work.title}
        </h3>
        <WorkStatusPill status={work.status} />
      </div>
      <p className="text-[13px] leading-[18px] text-muted-foreground [overflow-wrap:anywhere]" data-testid="work-root-line">
        {done ? t("done", { totals: totals(work) }) : waitingLine(work)}
      </p>
      {!done ? (
        <p className="text-xs text-fg-subtle tabular-nums" data-testid="work-root-totals">
          {totals(work)}
        </p>
      ) : null}
      {work.work_chat_id !== null ? (
        <Button asChild variant="outline" size="sm" className="w-fit">
          <Link href={chatHref(work.work_chat_id)} data-testid="work-root-open">
            {t("open")}
            <ArrowRight aria-hidden="true" />
          </Link>
        </Button>
      ) : null}
    </div>
  );
}
