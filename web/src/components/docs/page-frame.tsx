"use client";

import { ExternalLink, ShieldCheck } from "lucide-react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";

export function PageFrame({ url, title }: { url: string; title: string }) {
  const t = useTranslations("docs.read");
  return (
    <div className="flex flex-col gap-2" data-testid="docs-page">
      <iframe
        src={url}
        title={t("pageFrame", { title })}
        sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"
        referrerPolicy="no-referrer"
        className="h-[calc(100dvh-14rem)] min-h-[32rem] w-full rounded-md border border-border bg-white"
        data-testid="docs-page-frame"
      />
      <p className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="flex items-center gap-2">
          <ShieldCheck className="size-3.5 shrink-0" aria-hidden="true" />
          {t("pageNote")}
        </span>
        <Button asChild variant="link" size="sm" className="h-auto px-0">
          <a href={url} target="_blank" rel="noopener noreferrer" data-testid="docs-page-open">
            <ExternalLink aria-hidden="true" />
            {t("openPage")}
          </a>
        </Button>
      </p>
    </div>
  );
}
