"use client";

import { CircleDot } from "lucide-react";
import type { Route } from "next";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";

import { RunRef, Tag } from "@/components/data/identifier";
import { Meter, METER_TEXT } from "@/components/data/meter";
import type { UsageWindowView } from "@/components/data/usage-model";
import { Badge } from "@/components/ui/badge";
import { credentialHref } from "@/lib/credential-href";
import { cn } from "@/lib/utils";

import { StateCell } from "./account-cells";
import type { Quota, Use } from "./model-access-model";
import { ProviderLogo } from "./provider-logo";
import type { Account } from "./queries";

export function NameCell({ account, sub }: { account: Account; sub: string | null }) {
  return (
    <div className="flex min-w-48 items-center gap-2.5">
      <ProviderLogo provider={account.provider} />
      <span className="flex min-w-0 flex-col">
        <Link
          href={credentialHref(account.name)}
          className="font-mono text-[13px] font-medium [overflow-wrap:anywhere] text-foreground transition-colors hover:text-brand"
          data-account-name={account.name}
          data-testid="access-name"
        >
          {account.name}
        </Link>
        {sub ? <span className="text-xs text-fg-subtle [overflow-wrap:anywhere]">{sub}</span> : null}
      </span>
    </div>
  );
}

export function UseCell({ account, use, now }: { account: Account; use: Use; now: number }) {
  const t = useTranslations("accounts");
  if (use.kind === "inUse") {
    return (
      <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5" data-testid="access-use" data-use="inUse">
        <Badge variant="info">
          <CircleDot aria-hidden="true" />
          {t("access.inUse")}
        </Badge>
        {use.runs.map((run) => (
          <RunRef
            key={run.run_id}
            id={run.run_id}
            href={`/p/${encodeURIComponent(run.project)}/runs/${run.run_id}` as Route}
            label={t("heldLabel", { id: run.run_id, project: run.project })}
          />
        ))}
      </span>
    );
  }
  if (use.kind === "ready") {
    return (
      <span className="sr-only" data-testid="access-use" data-use="ready">
        {t("state.ready")}
      </span>
    );
  }
  return (
    <span data-testid="access-use" data-use={use.kind === "cooling" ? "cooling" : use.state}>
      <StateCell account={account} now={now} />
    </span>
  );
}

function WindowBar({ window, label }: { window: UsageWindowView; label: string }) {
  const t = useTranslations("accounts.access");
  const figure = window.limited ? t("limited") : t("percent", { percent: window.percent ?? 0 });
  return (
    <span className="inline-flex w-24 flex-col items-end gap-1" data-testid="access-quota" data-percent={window.percent ?? undefined}>
      <span className={cn("text-xs tabular-nums", METER_TEXT[window.tone])}>{figure}</span>
      <Meter value={window.percent ?? 0} tone={window.tone} label={label} valueText={figure} className="h-1.5" />
    </span>
  );
}

export function QuotaCell({ quota, which, name }: { quota: Quota; which: "session" | "weekly"; name: string }) {
  const t = useTranslations("accounts.access");
  const format = useFormatter();
  if (quota.kind === "stale") {
    const since = format.dateTime(new Date(quota.since), { dateStyle: "medium" });
    return (
      <span className="text-xs text-fg-subtle" title={t("staleTitle", { since })} data-testid="access-quota-stale">
        {t("stale")}
      </span>
    );
  }
  const window = quota.kind === "windows" ? quota[which] : null;
  if (!window) return <span className="text-fg-subtle">-</span>;
  return <WindowBar window={window} label={t(which === "session" ? "sessionOf" : "weeklyOf", { name })} />;
}

export function CostWeek({ cost }: { cost: number | null }) {
  const format = useFormatter();
  if (cost === null) return <span className="text-fg-subtle">-</span>;
  return <span data-testid="access-cost">{format.number(cost, { style: "currency", currency: "USD" })}</span>;
}

const COMPACT_PROJECTS = 2;

export function ProjectsCell({ projects }: { projects: readonly string[] }) {
  if (projects.length === 0) return <span className="text-xs text-fg-subtle">-</span>;
  const sorted = [...projects].sort();
  const rest = sorted.slice(COMPACT_PROJECTS);
  return (
    <span className="flex flex-nowrap items-center gap-1" data-testid="access-projects">
      {sorted.slice(0, COMPACT_PROJECTS).map((project) => (
        <Tag key={project} className="font-mono">
          {project}
        </Tag>
      ))}
      {rest.length > 0 ? (
        <span className="text-xs text-fg-subtle tabular-nums" title={rest.join(", ")}>
          <span aria-hidden="true">+{rest.length}</span>
          <span className="sr-only">{rest.join(", ")}</span>
        </span>
      ) : null}
    </span>
  );
}
