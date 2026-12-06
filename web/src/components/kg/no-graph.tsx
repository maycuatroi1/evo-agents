"use client";

import { Network } from "lucide-react";
import { useTranslations } from "next-intl";

import { EmptyState } from "@/components/states/states";

export function NoGraph() {
  const t = useTranslations("kg.builds");
  return (
    <EmptyState
      icon={Network}
      title={t("noGraphTitle")}
      description={t.rich("noGraphDescription", { code: (chunks) => <code className="font-mono">{chunks}</code> })}
    />
  );
}
