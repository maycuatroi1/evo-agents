"use client";

import { Archive, ArrowUpCircle, CircleDot, FileQuestion, FileWarning, Lock, ShieldCheck } from "lucide-react";
import { useTranslations } from "next-intl";

import { Tag } from "@/components/data/identifier";
import { useVisibilityName } from "@/components/data/visibility";
import { Badge } from "@/components/ui/badge";

import { isMemoryType, labelNames, type MemoryStatus, SHARED_TYPES, TYPE_ICONS } from "./memory-meta";

export function MemoryTypeBadge({ type, className }: { type: string; className?: string }) {
  const t = useTranslations("memories.types");
  const known = isMemoryType(type);
  const Icon = known ? TYPE_ICONS[type] : FileQuestion;
  const owned = !SHARED_TYPES.has(type);
  return (
    <Tag className={className} data-memory-type={type} title={owned ? t("ownerOnly") : undefined}>
      <Icon aria-hidden="true" />
      {known ? t(type) : type}
      {owned ? (
        <>
          <Lock aria-hidden="true" className="opacity-70" />
          <span className="sr-only">{t("ownerOnly")}</span>
        </>
      ) : null}
    </Tag>
  );
}

export function LabelBadge({
  label,
  unrestricted,
  className,
}: {
  label: Record<string, unknown>;
  unrestricted?: string;
  className?: string;
}) {
  const t = useTranslations("memories.label");
  const visibility = useVisibilityName();
  const { level, location } = labelNames(label);
  if (!level && !location) return null;
  const where = location === unrestricted ? null : location;
  const text = [level ? visibility(level) : null, where].filter(Boolean).join(" / ");
  const codes = [level, where].filter(Boolean).join(" / ");
  return (
    <Tag className={className} title={codes} data-label-level={level ?? ""}>
      <ShieldCheck aria-hidden="true" />
      <span className="sr-only">{t("label")}: </span>
      {text}
    </Tag>
  );
}

export function DeletedBadge() {
  const t = useTranslations("memories");
  return (
    <Badge variant="warning" className="gap-1">
      <Archive aria-hidden="true" />
      {t("deleted")}
    </Badge>
  );
}

const STATUS = {
  active: { icon: CircleDot, variant: "secondary" },
  stale: { icon: FileWarning, variant: "warning" },
  archived: { icon: Archive, variant: "secondary" },
  promoted: { icon: ArrowUpCircle, variant: "success" },
} as const;

export function MemoryStatusBadge({ status }: { status: MemoryStatus }) {
  const t = useTranslations("memories.status");
  const { icon: Icon, variant } = STATUS[status];
  return (
    <Badge variant={variant} className="gap-1" data-memory-status={status} data-testid="memory-status">
      <Icon aria-hidden="true" />
      {t(status)}
    </Badge>
  );
}
