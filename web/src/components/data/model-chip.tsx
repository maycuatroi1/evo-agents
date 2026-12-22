import { useTranslations } from "next-intl";

import { cn } from "@/lib/utils";

import { modelName, modelOf, type Ran } from "./model-name";

export function useModelText() {
  const t = useTranslations("runs");
  return (run: Ran): string | null => {
    const model = modelOf(run);
    if (!model) return null;
    return run.effort_used ? t("modelEffort", { model: modelName(model), effort: run.effort_used }) : modelName(model);
  };
}

export function ModelChip({ run, className }: { run: Ran; className?: string }) {
  const text = useModelText()(run);
  if (!text) return null;
  return (
    <span className={cn("whitespace-nowrap", className)} title={modelOf(run) ?? undefined} data-testid="run-model">
      {text}
    </span>
  );
}

export function ModelCell({ run }: { run: Ran }) {
  const t = useTranslations("runs");
  const model = modelOf(run);
  if (!model) return <span className="text-fg-subtle">-</span>;
  return (
    <span className="flex flex-col whitespace-nowrap" title={model} data-testid="run-model">
      <span className="font-medium text-foreground">{modelName(model)}</span>
      {run.effort_used ? (
        <span className="text-xs text-muted-foreground" data-testid="run-effort">
          {t("effort", { effort: run.effort_used })}
        </span>
      ) : null}
    </span>
  );
}
