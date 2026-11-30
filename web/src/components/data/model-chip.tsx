import { Identifier } from "@/components/data/identifier";
import { cn } from "@/lib/utils";

/**
 * The model a run ran on, as its worker reported it, else the one its dispatch asked for, in a mono chip cut to its
 * width, the whole name in its text for screen readers and in its title on hover; nothing when neither is known (the
 * runtime's own choice, not yet reported).
 */
export function ModelChip({ run, className }: { run: { model?: string | null; model_used?: string | null }; className?: string }) {
  const model = run.model_used || run.model;
  if (!model) return null;
  return <Identifier value={model} title={model} className={cn("max-w-44", className)} testId="run-model" />;
}
