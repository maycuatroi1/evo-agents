"use client";

import { useTranslations } from "next-intl";
import { useState } from "react";

import { SearchField } from "@/components/data/search-field";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { CORE_RUNTIMES, useRuntimeName } from "@/lib/runtimes";

import { keyModels } from "./model-access-model";
import type { ProviderAccount } from "./provider-queries";

export function ModelsDrawer({
  provider,
  prefix,
  onOpenChange,
}: {
  provider: ProviderAccount | null;
  prefix: string | null;
  onOpenChange: (open: boolean) => void;
}) {
  const t = useTranslations("accounts.access.drawer");
  const runtimeName = useRuntimeName();
  const [query, setQuery] = useState("");
  const models = provider ? keyModels(provider, prefix, query) : [];
  return (
    <Sheet
      open={provider !== null}
      onOpenChange={(open) => {
        if (!open) setQuery("");
        onOpenChange(open);
      }}
    >
      <SheetContent side="right" className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-md" data-testid="access-models-drawer">
        <SheetHeader className="border-b">
          <SheetTitle className="font-mono [overflow-wrap:anywhere]">{provider?.name ?? ""}</SheetTitle>
          <SheetDescription data-testid="access-models-runtimes">
            {t("runtimes", { runtimes: CORE_RUNTIMES.map(runtimeName).join(", ") })}
          </SheetDescription>
        </SheetHeader>
        <div className="flex min-h-0 flex-1 flex-col gap-3 p-4">
          <SearchField
            value={query}
            onCommit={setQuery}
            debounce={0}
            shortcut={false}
            label={t("search")}
            placeholder={t("searchPlaceholder")}
            clearLabel={t("clear")}
            testId="access-models-search"
          />
          <p className="text-xs text-fg-subtle tabular-nums" aria-live="polite" data-testid="access-models-count">
            {t("count", { count: models.length, total: provider?.models.length ?? 0 })}
          </p>
          {models.length === 0 ? (
            <p className="text-sm text-fg-subtle" data-testid="access-models-none">
              {t("none")}
            </p>
          ) : (
            <ul className="flex min-h-0 flex-col divide-y overflow-y-auto rounded-md border">
              {models.map((model) => (
                <li key={model} className="px-3 py-2 font-mono text-[13px] [overflow-wrap:anywhere]" data-testid="access-model">
                  {model}
                </li>
              ))}
            </ul>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
