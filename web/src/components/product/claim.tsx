import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

import { CLAIMS, type ClaimKey } from "./claims";
import { docHref } from "./links";

export const TEXT_LINK = "text-brand underline underline-offset-4 hover:text-brand-hover";

export function Claim({ id, className }: { id: ClaimKey; className?: string }) {
  const t = useTranslations("product.claims");
  const tags = Object.fromEntries(
    Object.entries(CLAIMS[id]).map(([tag, doc]) => [
      tag,
      (chunks: ReactNode) => (
        <a href={docHref(doc)} className={TEXT_LINK}>
          {chunks}
        </a>
      ),
    ]),
  );
  return (
    <p className={cn("text-sm text-pretty", className)} data-claim={id}>
      {t.rich(id, tags)}
    </p>
  );
}
