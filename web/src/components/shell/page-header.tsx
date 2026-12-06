import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  leading,
  status,
  tags,
  actions,
  sub,
  className,
  testId,
}: {
  title: ReactNode;
  leading?: ReactNode;
  status?: ReactNode;
  tags?: ReactNode;
  actions?: ReactNode;
  sub?: ReactNode;
  className?: string;
  testId?: string;
}) {
  return (
    <header className={cn("flex flex-col gap-1.5", className)} data-testid={testId}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <div className="flex max-w-full min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
          {leading}
          <h1 className="min-w-0 text-xl font-semibold tracking-tight text-balance [overflow-wrap:anywhere]">{title}</h1>
          {status}
          {tags}
        </div>
        {actions ? (
          <div className="ml-auto flex max-w-full min-w-0 flex-wrap items-center justify-end gap-2" data-slot="page-actions">
            {actions}
          </div>
        ) : null}
      </div>
      {sub ? (
        <p className="text-[13px] leading-[18px] text-pretty text-muted-foreground [overflow-wrap:anywhere]" data-slot="page-sub">
          {sub}
        </p>
      ) : null}
    </header>
  );
}
