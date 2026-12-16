import { cn } from "@/lib/utils";

import { countText, type NavCount } from "./nav";

const COUNT_TONE: Record<NavCount, string> = {
  openDecisions: "bg-attention-soft text-attention",
  activeRuns: "bg-running-soft text-running",
  unreadChats: "bg-attention-soft text-attention",
};
const COUNT_DOT: Record<NavCount, string> = {
  openDecisions: "bg-attention-solid",
  activeRuns: "bg-running",
  unreadChats: "bg-attention-solid",
};

export function CountPill({ count, value, testId, className }: { count: NavCount; value: number; testId?: string; className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-testid={testId}
      className={cn(
        "inline-flex h-4.5 min-w-4.5 shrink-0 items-center justify-center rounded-full px-1.25 text-[11px] leading-none font-medium tabular-nums",
        COUNT_TONE[count],
        className,
      )}
    >
      {countText(value)}
    </span>
  );
}

export function CountDot({ count }: { count: NavCount }) {
  return (
    <span
      aria-hidden="true"
      className={cn("absolute top-1 right-1 hidden size-1.5 rounded-full group-data-[collapsible=icon]:block", COUNT_DOT[count])}
    />
  );
}

export function CountMarks({ count, value, testId }: { count: NavCount; value: number; testId: string }) {
  return (
    <>
      <CountPill count={count} value={value} testId={testId} className="group-data-[collapsible=icon]:hidden" />
      <CountDot count={count} />
    </>
  );
}
