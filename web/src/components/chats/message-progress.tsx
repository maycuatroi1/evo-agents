"use client";

import { useTranslations } from "next-intl";

import type { ChatProgress } from "@/lib/chats";
import { cn } from "@/lib/utils";

import { WorkingLine } from "./turn-line";

const WAITING = new Set<ChatProgress["step"]>(["waiting", "inbox"]);

export function MessageProgress({
  progress,
  projectOf,
}: {
  progress: readonly ChatProgress[] | undefined;
  projectOf?: (handle: string) => string | null;
}) {
  const t = useTranslations("chats.message.progress");
  if (!progress?.length) return null;
  return (
    <div className="flex flex-col gap-0.5" data-testid="message-progress">
      {progress.map((item) => {
        if (item.step === "working") return <WorkingLine key={item.run_id} item={item} project={projectOf?.(item.handle) ?? null} />;
        const waiting = WAITING.has(item.step);
        const values = { handle: item.handle, worker: item.worker ?? "", repo: item.repo ?? "" };
        const key = item.step === "waiting" && !item.worker ? "waitingAny" : item.step;
        return (
          <p
            key={item.run_id}
            role="status"
            className="flex min-w-0 items-start gap-2 text-xs leading-5 text-muted-foreground"
            data-testid="message-progress-step"
            data-run-id={item.run_id}
            data-step={item.step}
          >
            <span className={cn("relative mt-1.5 inline-flex size-2 shrink-0 rounded-full", waiting ? "bg-neutral-solid" : "bg-running")} aria-hidden="true">
              {waiting ? null : <span className="absolute inset-0 animate-live-ping rounded-full bg-running" />}
            </span>
            <span className="min-w-0 [overflow-wrap:anywhere]">
              {t.rich(key, { ...values, agent: (chunks) => <span className="rounded-xs bg-brand/10 px-0.5 font-medium text-brand">{chunks}</span> })}
            </span>
          </p>
        );
      })}
    </div>
  );
}
