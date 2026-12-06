import { Identifier } from "@/components/data/identifier";
import { cn } from "@/lib/utils";

export function ModelChip({ run, className }: { run: { model?: string | null; model_used?: string | null }; className?: string }) {
  const model = run.model_used || run.model;
  if (!model) return null;
  return <Identifier value={model} title={model} className={cn("max-w-44", className)} testId="run-model" />;
}
