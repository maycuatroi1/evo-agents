import type { PlanStep } from "@/lib/plans";

export const GRAPH_FRAME = "flex h-[32rem] min-w-0 flex-col overflow-hidden rounded-md border bg-card md:h-[40rem]";

export type StepGraphProps = {
  project: string;
  planId: string;
  steps: PlanStep[];
  acceptance: unknown;
  matching: ReadonlySet<string> | null;
  onBoard: () => void;
};
