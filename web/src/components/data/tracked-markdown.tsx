import { type ReactNode, useMemo } from "react";

import { markedMarkdown } from "@/lib/marked-markdown";

import { SafeMarkdown } from "./markdown";

export function TrackedMarkdown({
  before,
  after,
  className,
  testId = "tracked-markdown",
  variant,
}: {
  before: string;
  after: string;
  className?: string;
  testId?: string;
  variant?: "card" | "page";
}): ReactNode {
  const source = useMemo(() => markedMarkdown(before, after), [before, after]);
  return (
    <SafeMarkdown tracked className={className} testId={testId} variant={variant}>
      {source}
    </SafeMarkdown>
  );
}
