"use client";

import { ScanEye } from "lucide-react";
import { useTranslations } from "next-intl";
import { useCallback } from "react";

import { cn } from "@/lib/utils";

import { Tag } from "./identifier";

export const VISIBILITY_LEVELS = ["public", "internal", "customer", "secret"] as const;
export type KnownVisibility = (typeof VISIBILITY_LEVELS)[number];

export function isKnownVisibility(level: string): level is KnownVisibility {
  return (VISIBILITY_LEVELS as readonly string[]).includes(level);
}

export function useVisibilityName(): (level: string) => string {
  const t = useTranslations("visibility.levels");
  return useCallback((level: string) => (isKnownVisibility(level) ? t(level) : level), [t]);
}

export function VisibilityLevel({
  level,
  className,
  testId,
}: {
  level: string | null | undefined;
  className?: string;
  testId?: string;
}) {
  const name = useVisibilityName();
  if (!level) {
    return (
      <span className={cn("text-muted-foreground", className)} data-testid={testId}>
        -
      </span>
    );
  }
  return (
    <span
      className={className}
      title={isKnownVisibility(level) ? level : undefined}
      data-level={level}
      data-testid={testId}
    >
      {name(level)}
    </span>
  );
}

export function VisibilityTag({ level, testId }: { level: string; testId?: string }) {
  const t = useTranslations("visibility");
  const name = useVisibilityName();
  return (
    <Tag title={isKnownVisibility(level) ? level : undefined} data-level={level} data-testid={testId}>
      <ScanEye aria-hidden="true" />
      {t("value", { level: name(level) })}
    </Tag>
  );
}
