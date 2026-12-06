"use client";

import { createContext, type ReactNode, useContext } from "react";

import { cn } from "@/lib/utils";

const InCard = createContext(false);

export function useInCard(): boolean {
  return useContext(InCard);
}

export function InFrame({ children }: { children: ReactNode }) {
  return <InCard.Provider value>{children}</InCard.Provider>;
}

export function DataCard({
  toolbar,
  footer,
  children,
  busy = false,
  className,
  testId,
}: {
  toolbar?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  busy?: boolean;
  className?: string;
  testId?: string;
}) {
  return (
    <div
      className={cn("flex min-w-0 flex-col overflow-hidden rounded-md border bg-card shadow-raised", className)}
      data-testid={testId}
    >
      <InCard.Provider value>
        {toolbar}
        <div aria-busy={busy || undefined} className={cn("min-w-0 transition-opacity", busy && "opacity-60")}>
          {children}
        </div>
        {footer ? <div className="border-t px-4 py-2 empty:hidden">{footer}</div> : null}
      </InCard.Provider>
    </div>
  );
}

export function DataToolbar({
  label,
  children,
  count,
  countTestId,
}: {
  label: string;
  children: ReactNode;
  count?: ReactNode;
  countTestId?: string;
}) {
  return (
    <div role="search" aria-label={label} className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-4 py-3">
      {children}
      {count !== undefined && count !== null ? (
        <p
          aria-live="polite"
          className="ml-auto text-xs leading-4 text-fg-subtle tabular-nums max-md:order-last max-md:ml-0 max-md:basis-full"
          data-testid={countTestId}
        >
          {count}
        </p>
      ) : null}
    </div>
  );
}
