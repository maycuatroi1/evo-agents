"use client";

import { Identifier } from "@/components/data/identifier";
import { cn } from "@/lib/utils";

const COMPACT_CHIPS = 2;

export function ChipList({
  items,
  empty,
  compact = false,
  label,
}: {
  items: string[];
  empty: string;
  compact?: boolean;
  label?: string;
}) {
  if (items.length === 0) return <span className={cn("text-muted-foreground", compact ? "text-xs" : "text-sm")}>{empty}</span>;
  const shown = compact ? items.slice(0, COMPACT_CHIPS) : items;
  const rest = items.slice(shown.length);
  return (
    <ul className={cn("flex gap-1", compact ? "flex-nowrap items-center" : "flex-wrap")} aria-label={label}>
      {shown.map((item) => (
        <li key={item} className="max-w-full min-w-0">
          <Identifier value={item} />
        </li>
      ))}
      {rest.length > 0 ? (
        <li className="shrink-0 text-xs text-fg-subtle tabular-nums" title={rest.join(", ")}>
          <span aria-hidden="true">+{rest.length}</span>
          <span className="sr-only">{rest.join(", ")}</span>
        </li>
      ) : null}
    </ul>
  );
}
