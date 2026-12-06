"use client";

import {
  AppWindow,
  BookA,
  BookCheck,
  CircleCheck,
  CircleDashed,
  CircleMinus,
  Eye,
  Gauge,
  Heading,
  History,
  type LucideIcon,
  Minus,
  MoveRight,
  PencilLine,
  Plus,
  Route as RouteIcon,
  Scale,
  Signature,
  Undo2,
} from "lucide-react";
import type { Route } from "next";
import { useTranslations } from "next-intl";

import { Identifier, Tag } from "@/components/data/identifier";
import { type StatusLook, StatusPill, type StatusPillProps } from "@/components/status/status-badge";

import type { ItemKind, SrsDiffItem, UseCaseState, VersionState } from "./api";

export const VERSION_LOOKS = {
  draft: { tone: "neutral", icon: CircleDashed },
  in_review: { tone: "review", icon: Eye },
  approved: { tone: "success", icon: CircleCheck },
  superseded: { tone: "outline", icon: CircleMinus },
  withdrawn: { tone: "outline", icon: Undo2 },
} as const satisfies Record<VersionState, StatusLook>;

export function VersionBadge({ state, ...props }: StatusPillProps & { state: VersionState }) {
  const t = useTranslations("srs.versionState");
  return <StatusPill look={VERSION_LOOKS[state]} label={t(state)} data-status={state} data-testid="srs-version-state" {...props} />;
}

export const CHANGE_LOOKS = {
  changed: { tone: "review", icon: PencilLine },
  added: { tone: "success", icon: Plus },
  removed: { tone: "danger", icon: Minus },
  moved: { tone: "neutral", icon: MoveRight },
} as const satisfies Record<SrsDiffItem["change"], StatusLook>;

export function ChangeBadge({ change, ...props }: StatusPillProps & { change: SrsDiffItem["change"] }) {
  const t = useTranslations("srs.change");
  return <StatusPill look={CHANGE_LOOKS[change]} label={t(change)} data-status={change} data-testid="srs-change" {...props} />;
}

export const CASE_LOOKS = {
  pending: { tone: "neutral", icon: CircleDashed },
  approved: { tone: "success", icon: CircleCheck },
  changes_requested: { tone: "attention", icon: Undo2 },
  superseded: { tone: "neutral", icon: CircleMinus },
} as const satisfies Record<UseCaseState, StatusLook>;

export function CaseStateBadge({ state, ...props }: StatusPillProps & { state: UseCaseState }) {
  const t = useTranslations("srs.review.cases.state");
  return <StatusPill look={CASE_LOOKS[state]} label={t(state)} data-status={state} data-testid="srs-case-state" {...props} />;
}

export const KIND_ICONS: Record<ItemKind, LucideIcon> = {
  section: Heading,
  use_case: RouteIcon,
  business_rule: Scale,
  screen: AppWindow,
  nfr: Gauge,
  cbr: BookCheck,
  glossary: BookA,
  approval_page: Signature,
  revision_history: History,
};

export function KindTag({ kind }: { kind: ItemKind }) {
  const t = useTranslations("srs.itemKind");
  const Icon = KIND_ICONS[kind];
  return (
    <Tag data-kind={kind}>
      <Icon aria-hidden="true" />
      {t(kind)}
    </Tag>
  );
}

export function CodeChip({ code, href, testId }: { code: string; href?: Route; testId?: string }) {
  return <Identifier value={code} href={href} testId={testId} data-code={code} />;
}

export function VersionChip({ number, href, label }: { number: number; href?: Route; label?: string }) {
  return <Identifier value={`v${number}`} href={href} linkLabel={label} data-version={number} />;
}
