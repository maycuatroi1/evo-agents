"use client";

import { CircleDashed, FileDiff, FlaskConicalOff, Repeat2 } from "lucide-react";
import { useTranslations } from "next-intl";

import { type StatusLook, StatusPill } from "@/components/status/status-badge";
import { cn } from "@/lib/utils";

import { useInsightFormat } from "./insight-format";
import { type FlaggedStatus, isFlagged } from "./probe-model";
import type { ProbeArmCount, ProbeStatus, ProbeWeekResult } from "./probe-queries";

export const PROBE_LOOKS = {
  recurring: { tone: "danger", icon: Repeat2 },
  not_reproduced: { tone: "neutral", icon: FlaskConicalOff },
  stale: { tone: "neutral", icon: FileDiff },
  unmeasured: { tone: "outline", icon: CircleDashed },
} as const satisfies Record<FlaggedStatus, StatusLook>;

export function ProbeFlag({ status, className }: { status: ProbeStatus; className?: string }) {
  const t = useTranslations("curator.probes.status");
  if (!isFlagged(status)) return null;
  return <StatusPill look={PROBE_LOOKS[status]} label={t(status)} className={className} data-testid="probe-flag" data-status={status} />;
}

export function ArmCount({ arm, side }: { arm: ProbeArmCount; side: "on" | "off" }) {
  const t = useTranslations("curator.probes");
  const format = useInsightFormat();
  if (arm.runs === 0) return <span className="text-fg-subtle" data-arm={side}>{t("notRun")}</span>;
  return (
    <span className="inline-flex flex-col items-end gap-0.5" data-arm={side} data-failed={arm.failed} data-runs={arm.runs}>
      <span className={cn(arm.failed > 0 && side === "on" ? "text-danger" : "text-foreground")}>{t("failed", { failed: arm.failed, runs: arm.runs })}</span>
      {arm.recurrence !== null ? <span className="text-xs text-fg-subtle">{t("recurrence", { share: format.percent(arm.recurrence) })}</span> : null}
    </span>
  );
}

export function ModelName({ runtime, model }: { runtime: string; model: string | null }) {
  const t = useTranslations("curator.probes");
  return (
    <span className="inline-flex min-w-0 flex-col">
      <span className={cn("text-xs [overflow-wrap:anywhere]", model === null ? "text-muted-foreground" : "font-mono text-foreground")}>{model ?? t("runtimeModel")}</span>
      <span className="font-mono text-xs text-fg-subtle">{runtime}</span>
    </span>
  );
}

export function ResultNotes({
  status,
  previous,
  reason,
  armsAt = null,
}: {
  status: ProbeStatus;
  previous: ProbeStatus | null;
  reason: string | null;
  armsAt?: ProbeWeekResult["arms_at"];
}) {
  const t = useTranslations("curator.probes");
  const atChange = armsAt === "change";
  if ((previous === null || previous === status) && !reason && !atChange) return null;
  return (
    <span className="flex min-w-0 flex-col gap-0.5 text-xs text-pretty text-fg-subtle">
      {previous !== null && previous !== status ? <span data-testid="probe-previous">{t("previous", { status: t(`word.${previous}`) })}</span> : null}
      {atChange ? <span data-testid="probe-arms-at" data-arms-at="change">{t("armsAtChange")}</span> : null}
      {reason ? <span className="[overflow-wrap:anywhere]" data-testid="probe-reason">{reason}</span> : null}
    </span>
  );
}
