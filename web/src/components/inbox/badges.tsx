"use client";

import {
  AtSign,
  Boxes,
  CalendarClock,
  CalendarDays,
  CalendarX,
  CircleArrowUp,
  CircleCheck,
  CirclePause,
  CircleX,
  ClipboardCheck,
  ClipboardList,
  DatabaseZap,
  FileCheck,
  FlaskConical,
  Gavel,
  Gauge,
  GitMerge,
  Goal,
  Hammer,
  Hourglass,
  Images,
  ListTree,
  IterationCw,
  KeyRound,
  LogIn,
  MessageCircleQuestionMark,
  MessageSquare,
  MessageSquareShare,
  MessageSquareText,
  Newspaper,
  OctagonPause,
  PowerOff,
  Puzzle,
  Rocket,
  Send,
  ServerCrash,
  ServerOff,
  ShieldAlert,
  ShieldCheck,
  ShieldQuestionMark,
  Store,
  Sunrise,
  Tags,
  Target,
  TimerOff,
  Trash2,
  TriangleAlert,
  type LucideIcon,
  Unplug,
  Upload,
  UserPlus,
  Wallet,
} from "lucide-react";
import { useTranslations } from "next-intl";

import { Tag } from "@/components/data/identifier";
import { StatusBadge } from "@/components/status/status-badge";
import { cn } from "@/lib/utils";

import type { AnswerAccess } from "./model";
import type { Decision, DecisionCategory, NoticeKind } from "./queries";

export const CATEGORY_ICON: Record<DecisionCategory, LucideIcon> = {
  deploy: Rocket,
  delete_data: Trash2,
  live_migration: DatabaseZap,
  external_send: Send,
  spend_money: Wallet,
  architecture: Boxes,
  scope: Target,
  // The categories of the classes of autonomy K5, K8 and K12 at ask: a merge, a credential, a grant or a policy.
  merge: GitMerge,
  credential: KeyRound,
  access: ShieldCheck,
  // What the agent of a local Claude Code session asks that is none of the above.
  question: MessageCircleQuestionMark,
  // What the agent of a chat run asks while it triages a failed run.
  triage: MessageSquare,
  // What a stopped release cycle asks its owner: go on, close it, or pause the schedule.
  release: Tags,
  // What the Loop asks a person after a work item failed a third time: retry it, drop it, or take it over.
  loop: IterationCw,
  // What the agent of a run with a browser asks when a page wants a sign-in: Done, or Skip.
  login: LogIn,
  // What the hub asks the principal of a run before it merges, deploys or releases for it (K5, K6 at ask).
  autonomy: ShieldQuestionMark,
  // What the agent of a plan run opens to wait for a time or an event of the hub, which the hub answers itself.
  wait: Hourglass,
};

export function DecisionCategoryBadge({ category, className }: { category: DecisionCategory; className?: string }) {
  const t = useTranslations("inbox.category");
  const Icon = CATEGORY_ICON[category];
  return (
    <Tag className={className} data-category={category} data-testid="decision-category">
      <Icon aria-hidden="true" />
      {t(category)}
    </Tag>
  );
}

export const NOTICE_LOOK: Record<NoticeKind, { icon: LucideIcon }> = {
  push_default_branch: { icon: Upload },
  merge_default_branch: { icon: GitMerge },
  plan_finished: { icon: CircleCheck },
  run_failed: { icon: CircleX },
  curator_brief: { icon: Sunrise },
  curator_paused: { icon: CirclePause },
  author_waiting: { icon: MessageCircleQuestionMark },
  chat_mention: { icon: AtSign },
  chat_added: { icon: UserPlus },
  chat_mention_bridge: { icon: MessageSquareShare },
  plugin_disabled: { icon: Unplug },
  builder_proposal: { icon: Hammer },
  canvas_baseline: { icon: ClipboardCheck },
  merge_paused: { icon: PowerOff },
  release: { icon: Tags },
  pm_daily: { icon: ClipboardList },
  pm_escalation: { icon: TriangleAlert },
  run_outputs: { icon: Images },
  loop_paused: { icon: OctagonPause },
  goal_review: { icon: Goal },
  loop_brief: { icon: IterationCw },
  plugin_notice: { icon: Puzzle },
  browser_needs_login: { icon: LogIn },
  autonomy: { icon: ShieldCheck },
  worker_doctor: { icon: ShieldAlert },
  curator_probe_report: { icon: FlaskConical },
  opportunity_window: { icon: CalendarClock },
  market_install_request: { icon: Store },
  market_license_expiring: { icon: CalendarClock },
  today: { icon: CalendarDays },
  kg_optimize: { icon: Gauge },
  kg_pipeline: { icon: DatabaseZap },
  system_daily_cap: { icon: Wallet },
  srs_review: { icon: ClipboardCheck },
  srs_reviewed: { icon: FileCheck },
  srs_comment: { icon: MessageSquareText },
  ops_cap: { icon: Wallet },
  ops_paused: { icon: OctagonPause },
  ops_digest: { icon: ClipboardList },
  cron_paused: { icon: CirclePause },
  run_admin_action: { icon: ShieldCheck },
  kg_build_halted: { icon: DatabaseZap },
  network_unreached: { icon: Unplug },
  machine_stopped: { icon: ServerOff },
  run_stuck: { icon: TimerOff },
  plan_idle: { icon: CalendarX },
  hub_behind: { icon: CircleArrowUp },
  agent_pool_empty: { icon: ServerCrash },
  srs_adopt: { icon: ListTree },
  rule_proposed: { icon: Gavel },
  channel_digest: { icon: Newspaper },
  // A core plugin's kind the web names (inbox.noticeKind): the feature tasks tells a member a task was assigned to them.
  tasks_assigned: { icon: ClipboardList },
};

/** Whether the web has a name and an icon for a kind of notice; a core plugin's own kind may have none. */
export function isNoticeKind(kind: string): kind is NoticeKind {
  return Object.hasOwn(NOTICE_LOOK, kind);
}

/** What a notice is about, as the kit's tag: a kind is a name with square corners, never a round state pill. */
export function NoticeKindBadge({ kind, className }: { kind: string; className?: string }) {
  const t = useTranslations("inbox.noticeKind");
  const Icon = isNoticeKind(kind) ? NOTICE_LOOK[kind].icon : Puzzle;
  return (
    <Tag className={className} data-kind={kind} data-testid="notice-kind">
      <Icon aria-hidden="true" />
      {isNoticeKind(kind) ? t(kind) : kind}
    </Tag>
  );
}

/** A decision as a notification: "Decision", with the icon the run pages use for a run that waits for one. */
export function DecisionKindBadge({ className }: { className?: string }) {
  const t = useTranslations("inbox.kind");
  return (
    <Tag className={className} data-kind="decision" data-testid="notification-kind">
      <MessageSquare aria-hidden="true" />
      {t("decision")}
    </Tag>
  );
}

/** The option the agent recommends, as the kit's brand tag "Agent's pick". */
/** An option that says not yet: choosing it keeps the decision open, and the agent hears nothing. */
export function WaitsTag({ className }: { className?: string }) {
  const t = useTranslations("inbox.decision");
  return (
    <Tag className={cn("bg-surface-sunken text-muted-foreground", className)} data-testid="decision-option-waits">
      {t("keepsOpen")}
    </Tag>
  );
}

export function AgentPickTag({ className }: { className?: string }) {
  const t = useTranslations("inbox.decision");
  return (
    <Tag className={cn("bg-brand-soft text-brand", className)} data-testid="decision-recommended">
      {t("agentsPick")}
    </Tag>
  );
}

/** The decision's state as the kit's pill: Waiting for you for the run's owner, Waiting for its owner for anyone else. */
export function DecisionStatePill({ decision, access, size }: { decision: Decision; access: AnswerAccess; size?: "lg" }) {
  const t = useTranslations("inbox.decision");
  const label =
    decision.state === "open" ? (access === "answer" ? t("waitingYou") : access === "notOwner" ? t("waitingFor", { owner: decision.asked_of }) : undefined) : undefined;
  return <StatusBadge kind="decision" status={decision.state} label={label} size={size} />;
}
