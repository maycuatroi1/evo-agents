"use client";

import {
  Activity,
  Ban,
  CalendarClock,
  CircleCheck,
  CircleDashed,
  CircleDot,
  CircleHelp,
  CircleMinus,
  CircleOff,
  CirclePause,
  CirclePlay,
  ClockAlert,
  CircleX,
  Clock,
  CopyX,
  Eye,
  GitMerge,
  Hand,
  Hourglass,
  LoaderCircle,
  Lock,
  type LucideIcon,
  MessageSquare,
  Moon,
  MoonStar,
  OctagonPause,
  Terminal,
  ThumbsDown,
  TimerOff,
  Unplug,
  WifiOff,
  Workflow,
} from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import type { ComponentProps, ReactNode } from "react";

import type { components } from "@/lib/api/schema";
import type { RepoStatus } from "@/lib/plans";
import { cn } from "@/lib/utils";

type Schemas = components["schemas"];

export type RunStatus = Schemas["Run"]["state"];
export type WorkerStatus = Exclude<Schemas["Worker"]["status"], "online"> | "idle" | "busy";
export type PlanStatus = Schemas["PlanSummary"]["area"] | "pending" | "blocked";
export type StepStatus = Schemas["StepReport"]["status"] | "blocked";
export type DecisionStatus = Schemas["Decision"]["state"];
export type ProposalStatus = Schemas["ProposalSummary"]["state"];
export type CuratorStatusWord = NonNullable<Schemas["CuratorStatus"]["state"]> | "off";
export type { RepoStatus };

type StatusOfKind = {
  run: RunStatus;
  worker: WorkerStatus;
  plan: PlanStatus;
  step: StepStatus;
  repo: RepoStatus;
  decision: DecisionStatus;
  proposal: ProposalStatus;
  curator: CuratorStatusWord;
};
export type StatusKind = keyof StatusOfKind;
export type StatusOf<K extends StatusKind> = StatusOfKind[K];

export type StatusTone = "neutral" | "running" | "attention" | "review" | "success" | "danger" | "outline";

export type StatusLook = {
  tone: StatusTone;
  icon: LucideIcon;
  dot?: "live" | "static";
};

const RUN = {
  queued: { tone: "neutral", icon: Clock },
  leased: { tone: "running", icon: Hand, dot: "static" },
  running: { tone: "running", icon: CirclePlay, dot: "live" },
  interactive: { tone: "running", icon: Terminal },
  verifying: { tone: "review", icon: LoaderCircle },
  waiting: { tone: "attention", icon: MessageSquare },
  review: { tone: "review", icon: Eye },
  parked: { tone: "attention", icon: OctagonPause },
  done: { tone: "success", icon: CircleCheck },
  failed: { tone: "danger", icon: CircleX },
  lost: { tone: "neutral", icon: Unplug },
  cancelled: { tone: "outline", icon: Ban },
  idle: { tone: "neutral", icon: CirclePause },
  ended: { tone: "outline", icon: CircleOff },
} as const satisfies Record<RunStatus, StatusLook>;

const WORKER = {
  idle: { tone: "success", icon: CircleCheck },
  busy: { tone: "running", icon: Activity, dot: "live" },
  draining: { tone: "attention", icon: Hourglass },
  offline: { tone: "danger", icon: WifiOff },
  revoked: { tone: "outline", icon: Ban },
} as const satisfies Record<WorkerStatus, StatusLook>;

const PLAN = {
  pending: { tone: "neutral", icon: CircleDashed },
  active: { tone: "running", icon: Workflow, dot: "live" },
  blocked: { tone: "attention", icon: Lock },
  completed: { tone: "success", icon: CircleCheck },
} as const satisfies Record<PlanStatus, StatusLook>;

const STEP = {
  pending: { tone: "neutral", icon: CircleDashed },
  in_progress: { tone: "running", icon: CircleDot },
  blocked: { tone: "attention", icon: Lock },
  done: { tone: "success", icon: CircleCheck },
} as const satisfies Record<StepStatus, StatusLook>;

const REPO = {
  merged: { tone: "success", icon: GitMerge },
  done: { tone: "success", icon: CircleCheck },
  in_progress: { tone: "running", icon: CircleDot },
  pending: { tone: "neutral", icon: CircleDashed },
  "not-needed": { tone: "outline", icon: CircleMinus },
} as const satisfies Record<RepoStatus, StatusLook>;

const DECISION = {
  open: { tone: "attention", icon: MessageSquare },
  answered: { tone: "success", icon: CircleCheck },
  expired: { tone: "neutral", icon: TimerOff },
  cancelled: { tone: "outline", icon: Ban },
} as const satisfies Record<DecisionStatus, StatusLook>;

const PROPOSAL = {
  open: { tone: "attention", icon: MessageSquare },
  deferred: { tone: "neutral", icon: CalendarClock },
  accepted: { tone: "success", icon: CircleCheck },
  rejected: { tone: "outline", icon: ThumbsDown },
  dropped: { tone: "outline", icon: CopyX },
} as const satisfies Record<ProposalStatus, StatusLook>;

const CURATOR = {
  running: { tone: "running", icon: CirclePlay },
  on_duty: { tone: "neutral", icon: MoonStar },
  idle: { tone: "outline", icon: Moon },
  paused: { tone: "attention", icon: CirclePause },
  off: { tone: "outline", icon: CircleOff },
} as const satisfies Record<CuratorStatusWord, StatusLook>;

export const STATUS_LOOKS: { [K in StatusKind]: Record<StatusOf<K>, StatusLook> } = {
  run: RUN,
  worker: WORKER,
  plan: PLAN,
  step: STEP,
  repo: REPO,
  decision: DECISION,
  proposal: PROPOSAL,
  curator: CURATOR,
};

export const QUIET_LOOK: StatusLook = { tone: "attention", icon: ClockAlert };

export const OTHER_LOOK: StatusLook = { tone: "outline", icon: CircleHelp };

export function statusLook<K extends StatusKind>(kind: K, status: StatusOf<K>): StatusLook {
  return STATUS_LOOKS[kind][status];
}

const PILL_TONE: Record<StatusTone, string> = {
  neutral: "bg-muted text-muted-foreground",
  running: "bg-running-soft text-running",
  attention: "bg-attention-soft text-attention",
  review: "bg-review-soft text-review",
  success: "bg-success-soft text-success",
  danger: "bg-danger-soft text-danger",
  outline: "bg-transparent text-muted-foreground inset-ring inset-ring-border-strong",
};

export const TONE_TEXT: Record<StatusTone, string> = {
  neutral: "text-muted-foreground",
  running: "text-running",
  attention: "text-attention",
  review: "text-review",
  success: "text-success",
  danger: "text-danger",
  outline: "text-muted-foreground",
};

const TEST_ID: Record<StatusKind, string> = {
  run: "run-state",
  worker: "worker-status",
  plan: "plan-state",
  step: "step-status",
  repo: "repo-status",
  decision: "decision-state",
  proposal: "proposal-state",
  curator: "curator-state",
};

type StatusKey = { [K in StatusKind]: `${K}.${StatusOf<K>}` }[StatusKind];

export function useStatusText<K extends StatusKind>(kind: K): (status: StatusOf<K>) => string {
  const t = useTranslations("status");
  // A state without words in messages/vi.json fails typecheck here; messages.test.ts keeps en.json in step.
  return (status) => t(`${kind}.${status}` as StatusKey);
}

function Mark({ look }: { look: StatusLook }) {
  if (look.dot) {
    return (
      <span
        className="relative mx-[3px] inline-flex size-2 shrink-0 rounded-full bg-current"
        aria-hidden="true"
        data-slot="status-mark"
        data-live={look.dot === "live" ? "true" : undefined}
      >
        {look.dot === "live" ? <span className="absolute inset-0 animate-live-ping rounded-full bg-current" /> : null}
      </span>
    );
  }
  return <look.icon className="size-3.5 shrink-0" aria-hidden="true" data-slot="status-mark" />;
}

export type StatusPillProps = Omit<ComponentProps<"span">, "children"> & {
  size?: "default" | "lg";
};

export function StatusPill({ look, label, size = "default", className, ...props }: StatusPillProps & { look: StatusLook; label: ReactNode }) {
  return (
    <span
      data-slot="status-badge"
      data-tone={look.tone}
      className={cn(
        "inline-flex w-fit max-w-full shrink-0 items-center gap-1.5 rounded-full leading-none font-medium whitespace-nowrap",
        size === "lg" ? "h-[26px] pr-[11px] pl-[9px] text-[13px]" : "h-[22px] pr-[9px] pl-[7px] text-xs",
        PILL_TONE[look.tone],
        className,
      )}
      {...props}
    >
      <Mark look={look} />
      <span className="min-w-0 truncate">{label}</span>
    </span>
  );
}

type StatusBadgeProps = { [K in StatusKind]: { kind: K; status: StatusOf<K> } }[StatusKind] &
  StatusPillProps & {
    label?: ReactNode;
    quiet?: { since: number; ms: number } | null;
  };

export function StatusBadge({ kind, status, label, quiet, ...props }: StatusBadgeProps) {
  const text = useStatusText(kind);
  const t = useTranslations("status");
  const format = useFormatter();
  if (quiet) {
    const minutes = Math.floor(quiet.ms / 60_000);
    const at = format.dateTime(new Date(quiet.since), { dateStyle: "medium", timeStyle: "short" });
    return (
      <StatusPill
        look={QUIET_LOOK}
        label={t("quiet", { hours: Math.floor(minutes / 60), minutes: minutes % 60 })}
        title={t("quietTitle", { state: text(status as never), at })}
        data-kind={kind}
        data-status={status}
        data-quiet="true"
        data-testid={TEST_ID[kind]}
        {...props}
      />
    );
  }
  const look = STATUS_LOOKS[kind][status as never] as StatusLook;
  return (
    <StatusPill
      look={look}
      label={label ?? text(status as never)}
      data-kind={kind}
      data-status={status}
      data-testid={TEST_ID[kind]}
      {...props}
    />
  );
}

export function OtherStatusBadge({ raw, ...props }: StatusPillProps & { raw: string | null }) {
  const t = useTranslations("status");
  return <StatusPill look={OTHER_LOOK} label={t("other", { status: raw ?? "?" })} data-status="other" {...props} />;
}

export function LookIcon({ look, label, className, ...props }: { look: StatusLook; label: string } & Omit<ComponentProps<"span">, "children">) {
  return (
    <span className={cn("inline-flex shrink-0", TONE_TEXT[look.tone], className)} title={label} {...props}>
      <look.icon className="size-4" aria-hidden="true" />
      <span className="sr-only">{label}</span>
    </span>
  );
}

export function StatusIcon<K extends StatusKind>({ kind, status, className }: { kind: K; status: StatusOf<K>; className?: string }) {
  const text = useStatusText(kind);
  return <LookIcon look={STATUS_LOOKS[kind][status]} label={text(status)} className={className} data-status={status} />;
}
