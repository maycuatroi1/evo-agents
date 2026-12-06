import type { Run } from "./queries";

export type Spend = NonNullable<Run["spend"]>;
export type ModelSpend = Spend["models"][number];

export type CostSource = "reported" | "estimated" | "mixed";

export function costSource(spend: { reported_usd: number | null; estimated_usd: number | null }): CostSource | null {
  const reported = spend.reported_usd !== null;
  const estimated = spend.estimated_usd !== null && spend.estimated_usd > 0;
  if (reported && estimated) return "mixed";
  if (reported) return "reported";
  return spend.estimated_usd !== null ? "estimated" : null;
}

export function runCost(run: Pick<Run, "spend">): { amount: number; source: CostSource } | null {
  const spend = run.spend;
  if (!spend || spend.cost_usd === null) return null;
  return { amount: spend.cost_usd, source: costSource(spend) ?? "reported" };
}

export function modelLabel(model: string): string {
  return model || "-";
}
