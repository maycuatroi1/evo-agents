"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink as ExternalIcon } from "lucide-react";
import { useTranslations } from "next-intl";
import { type ReactNode, useCallback, useMemo } from "react";

import { browserApi } from "@/lib/api/browser";
import { projectQuery } from "@/lib/queries";
import { cn } from "@/lib/utils";

import { type RepoWeb, repoWeb, splitLinks } from "./forge";

export const EXTERNAL_REL = "noopener noreferrer";

const ON_CARD = "rounded-xs text-brand underline decoration-brand/40 underline-offset-4 transition-colors hover:text-brand-hover hover:decoration-current";
const ON_TERM = "rounded-xs text-term-agent underline decoration-term-agent/50 underline-offset-2 hover:decoration-current";

export function useNewTabLabel() {
  const t = useTranslations("runs.detail");
  return useCallback((label: string) => t("newTab", { label }), [t]);
}

export function ExternalLink({
  href,
  label,
  children,
  tone = "card",
  icon = false,
  className,
  testId,
}: {
  href: string;
  label: string;
  children?: ReactNode;
  tone?: "card" | "term";
  icon?: boolean;
  className?: string;
  testId?: string;
}) {
  const named = useNewTabLabel();
  return (
    <a
      href={href}
      target="_blank"
      rel={EXTERNAL_REL}
      aria-label={named(label)}
      className={cn(tone === "term" ? ON_TERM : ON_CARD, icon && "inline-flex max-w-full min-w-0 items-center gap-1", className)}
      data-testid={testId}
    >
      {icon ? <span className="min-w-0 [overflow-wrap:anywhere]">{children ?? label}</span> : (children ?? label)}
      {icon ? <ExternalIcon className="size-3 shrink-0" aria-hidden="true" /> : null}
    </a>
  );
}

export function LinkedText({ text, tone = "card" }: { text: string; tone?: "card" | "term" }) {
  const pieces = useMemo(() => splitLinks(text), [text]);
  if (pieces.length === 1 && pieces[0].href === null) return <>{text}</>;
  return (
    <>
      {pieces.map((piece, index) =>
        piece.href ? (
          <ExternalLink key={index} href={piece.href} label={piece.text} tone={tone} testId="external-link" />
        ) : (
          piece.text
        ),
      )}
    </>
  );
}

export function useRepoWeb(project: string): (name: string | null | undefined) => RepoWeb | null {
  const { data } = useQuery(projectQuery(browserApi, project));
  const origins = useMemo(() => new Map((data?.repos ?? []).map((repo) => [repo.name, repo.origin ?? null])), [data]);
  return useCallback((name) => (name ? repoWeb(origins.get(name)) : null), [origins]);
}
