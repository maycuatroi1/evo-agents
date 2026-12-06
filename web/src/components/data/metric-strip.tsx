"use client";

import { ChevronRight, type LucideIcon } from "lucide-react";
import type { Route } from "next";
import dynamic from "next/dynamic";
import Link from "next/link";
import { type ReactNode, useId } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

function SparklineSkeleton() {
  return <Skeleton className="h-full w-full rounded-xs" />;
}

const Sparkline = dynamic(() => import("./sparkline"), { ssr: false, loading: SparklineSkeleton });

export type MetricTone = "running" | "attention";

export type Metric = {
  id: string;
  label: string;
  icon: LucideIcon;
  value: number;
  display?: string;
  href?: Route;
  extra?: string | null;
  meta?: ReactNode;
  tone?: MetricTone;
  live?: boolean;
  inFlight?: boolean;
  series?: { values: readonly number[]; label: string } | null;
};

const GRID: Record<number, string> = {
  1: "grid-cols-1",
  2: "grid-cols-2",
  3: "grid-cols-1 sm:grid-cols-3",
  4: "grid-cols-2 lg:grid-cols-4",
  5: "grid-cols-2 lg:grid-cols-5 [&>*:last-child]:max-lg:col-span-2",
};

const TONE_VALUE: Record<MetricTone, string> = {
  running: "text-running",
  attention: "text-attention",
};

function MetricCell({ metric }: { metric: Metric }) {
  const { icon: Icon, value, tone, href } = metric;
  const zero = value === 0;
  const ids = useId();
  const described = [`${ids}-value`, metric.meta ? `${ids}-meta` : ""].filter(Boolean).join(" ");
  return (
    <div
      className={cn(
        "flex min-w-0 flex-col gap-0.5 bg-card px-4 py-3",
        // A cell with a page: its label's link covers it, so a click or tap anywhere in the cell opens the page.
        href && "group/metric relative transition-colors hover:bg-accent",
      )}
      data-testid={`summary-${metric.id}`}
      data-value={value}
    >
      <dt className="flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
        {metric.live ? (
          <span className="relative inline-flex size-2 shrink-0" aria-hidden="true">
            <span className={cn("size-2 rounded-full", zero ? "bg-neutral-solid" : "bg-running")} />
            {zero ? null : <span className="absolute inset-0 animate-live-ping rounded-full bg-running" />}
          </span>
        ) : (
          <Icon className="size-3.5 shrink-0" aria-hidden="true" />
        )}
        {href ? (
          <Link
            href={href}
            aria-describedby={described}
            className={cn(
              "truncate group-hover/metric:text-foreground",
              "after:absolute after:inset-0 after:content-[''] focus-visible:outline-none",
              "focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-ring",
            )}
            data-testid={`summary-${metric.id}-link`}
          >
            {metric.label}
          </Link>
        ) : (
          <span className="truncate">{metric.label}</span>
        )}
        {href ? (
          <ChevronRight className="ml-auto size-3.5 shrink-0 text-fg-subtle group-hover/metric:text-foreground" aria-hidden="true" />
        ) : null}
      </dt>
      <dd
        id={`${ids}-value`}
        className={cn(
          "flex items-baseline gap-2 text-2xl leading-[30px] font-semibold tracking-[-0.01em] tabular-nums",
          zero ? "text-fg-subtle" : tone ? TONE_VALUE[tone] : "text-foreground",
        )}
        data-testid={`summary-${metric.id}-value`}
      >
        {metric.display ?? value}
        {metric.extra ? <small className="truncate text-[13px] leading-[18px] font-normal tracking-normal text-fg-subtle">{metric.extra}</small> : null}
      </dd>
      {metric.series ? (
        <dd className="mt-1" data-testid={`summary-${metric.id}-series`}>
          <div role="img" aria-label={metric.series.label} className="h-[22px] w-full">
            <div aria-hidden="true" className="h-full w-full">
              <Sparkline values={metric.series.values} />
            </div>
          </div>
        </dd>
      ) : null}
      {metric.meta ? (
        <dd id={`${ids}-meta`} className="truncate text-xs text-fg-subtle">
          {metric.meta}
        </dd>
      ) : null}
    </div>
  );
}

export function MetricStrip({
  label,
  metrics,
  quiet,
  testId,
}: {
  label: string;
  metrics: readonly Metric[];
  quiet?: ReactNode;
  testId?: string;
}) {
  const inFlight = metrics.filter((metric) => metric.inFlight);
  const calm = quiet !== undefined && inFlight.length > 0 && inFlight.every((metric) => metric.value === 0);
  return (
    <section aria-label={label} data-testid={testId} data-quiet={calm || undefined}>
      {calm ? (
        quiet
      ) : (
        <dl className={cn("grid gap-px overflow-hidden rounded-md border bg-border shadow-raised", GRID[metrics.length] ?? GRID[4])}>
          {metrics.map((metric) => (
            <MetricCell key={metric.id} metric={metric} />
          ))}
        </dl>
      )}
    </section>
  );
}

export function QuietLine({ icon: Icon, title, children, action, testId }: { icon: LucideIcon; title: string; children: ReactNode; action?: ReactNode; testId?: string }) {
  return (
    <div
      className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md border bg-surface-sunken px-4 py-3 text-[13px] leading-[18px]"
      data-testid={testId}
    >
      <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
      <p className="min-w-0 flex-1 text-pretty text-muted-foreground">
        <span className="font-semibold text-foreground">{title}</span> {children}
      </p>
      {action ? <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div> : null}
    </div>
  );
}
