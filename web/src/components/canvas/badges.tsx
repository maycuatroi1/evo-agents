"use client";

import {
  Ban,
  Bot,
  CircleCheck,
  CircleHelp,
  ClipboardCheck,
  FileText,
  FlaskConical,
  Gauge,
  type LucideIcon,
  MessageSquareQuote,
  Mic,
  Minus,
  RadioTower,
  Sparkles,
  Store,
  ThumbsDown,
  ThumbsUp,
  TimerOff,
  UserRound,
} from "lucide-react";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { BrandMark } from "@/components/brand";
import { Identifier, Tag } from "@/components/data/identifier";
import { type StatusLook, StatusPill, type StatusPillProps } from "@/components/status/status-badge";
import { cn } from "@/lib/utils";

import type { BaselineStatus, CanvasProvenance, Confidence, Direction, EvidenceKind, Verdict } from "./api";

export { CLAIM_STATUS_LOOKS as STATUS_LOOKS, ClaimStatusBadge } from "@/components/status/claim-status";

const BASELINE_LOOKS = {
  proposed: { tone: "attention", icon: ClipboardCheck },
  approved: { tone: "success", icon: CircleCheck },
  expired: { tone: "outline", icon: TimerOff },
} as const satisfies Record<BaselineStatus, StatusLook>;

export function BaselineStatusBadge({ status, ...props }: StatusPillProps & { status: BaselineStatus }) {
  const t = useTranslations("canvas.baselineStatus");
  return <StatusPill look={BASELINE_LOOKS[status]} label={t(status)} data-status={status} data-testid="baseline-status" {...props} />;
}

export function ClaimCode({ code, href, testId = "claim-code" }: { code: string; href?: Route; testId?: string }) {
  return <Identifier value={code} href={href} testId={testId} data-claim={code} />;
}

export function ConfidenceTag({ confidence }: { confidence: Confidence }) {
  const t = useTranslations("canvas.confidence");
  return (
    <Tag data-confidence={confidence} title={t("title", { confidence: t(confidence) })}>
      <Gauge aria-hidden="true" />
      {t(confidence)}
    </Tag>
  );
}

const KIND_ICONS: Record<EvidenceKind, LucideIcon> = {
  signal: RadioTower,
  feedback: MessageSquareQuote,
  interview: Mic,
  experiment: FlaskConical,
  market: Store,
  doc: FileText,
  simulation: Bot,
};

export function EvidenceKindTag({ kind }: { kind: EvidenceKind }) {
  const t = useTranslations("canvas.evidenceKind");
  const Icon = KIND_ICONS[kind];
  return (
    <Tag data-kind={kind} data-testid="evidence-kind">
      <Icon aria-hidden="true" />
      {t(kind)}
    </Tag>
  );
}

const DIRECTION_ICONS: Record<Direction, LucideIcon> = { supports: ThumbsUp, contradicts: ThumbsDown, neutral: Minus };

export function DirectionTag({ direction }: { direction: Direction }) {
  const t = useTranslations("canvas.direction");
  const Icon = DIRECTION_ICONS[direction];
  return (
    <Tag
      data-direction={direction}
      data-testid="evidence-direction"
      className={cn(direction === "supports" && "bg-success-soft text-success", direction === "contradicts" && "bg-danger-soft text-danger")}
    >
      <Icon aria-hidden="true" />
      {t(direction)}
    </Tag>
  );
}

const VERDICT_ICONS: Record<Verdict, LucideIcon> = { supports: ThumbsUp, contradicts: ThumbsDown, irrelevant: Ban };

export function VerdictTag({ verdict }: { verdict: Verdict | null }) {
  const t = useTranslations("canvas.verdict");
  const Icon = verdict ? VERDICT_ICONS[verdict] : CircleHelp;
  return (
    <Tag data-verdict={verdict ?? "waiting"} data-testid="judging-verdict" className={cn(verdict === null && "bg-attention-soft text-attention")}>
      <Icon aria-hidden="true" />
      {t(verdict ?? "waiting")}
    </Tag>
  );
}

export function SyntheticTag() {
  const t = useTranslations("canvas.evidence");
  return (
    <Tag data-testid="synthetic" className="bg-review-soft text-review" title={t("syntheticTitle")}>
      <Sparkles aria-hidden="true" />
      {t("synthetic")}
    </Tag>
  );
}

export function Provenance({ provenance }: { provenance: CanvasProvenance }) {
  const t = useTranslations("canvas.provenance");
  if (provenance.actor === "hub") {
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5" data-actor="hub">
        <BrandMark className="size-4 shrink-0" />
        <span className="font-medium text-foreground">{t("hub")}</span>
      </span>
    );
  }
  const Icon = provenance.actor === "agent" ? Bot : UserRound;
  const who = provenance.login ?? t("someone");
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5" data-actor={provenance.actor}>
      <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {provenance.actor === "agent" ? (
          <>
            <span className="font-medium text-foreground">{t("agent")}</span> {t("forMember", { login: who })}
            {provenance.model ? <span className="text-fg-subtle"> {t("model", { model: provenance.model })}</span> : null}
          </>
        ) : (
          <span className="font-medium text-foreground">{who}</span>
        )}
      </span>
    </span>
  );
}
