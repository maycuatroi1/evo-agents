"use client";

import { Archive } from "lucide-react";
import { useTranslations } from "next-intl";

import { SandboxBadge } from "@/components/data/sandbox";
import { Badge } from "@/components/ui/badge";

import type { DocsDocumentSummary } from "./api";

export function DocumentBadges({ doc }: { doc: DocsDocumentSummary }) {
  const t = useTranslations("docs.documents");
  return (
    <>
      {doc.archived_at ? (
        <Badge variant="secondary" data-testid="docs-archived-badge">
          <Archive aria-hidden="true" />
          {t("archived")}
        </Badge>
      ) : null}
      <SandboxBadge item={doc} />
    </>
  );
}
