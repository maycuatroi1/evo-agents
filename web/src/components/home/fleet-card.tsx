"use client";

import { useQuery } from "@tanstack/react-query";
import { Server } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { NAME_LINK } from "@/components/data/identifier";
import { LoadingState } from "@/components/states/states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { CpuMeter, DiskMeter, MemoryMeter } from "@/components/data/machine-meter";
import { MachinePills } from "@/components/status/machine-status";
import { machineReport, myMachines } from "@/lib/machines";
import { type Machine, machineHref, machinesQuery, WORKERS_HREF } from "@/components/workers/queries";
import { browserApi } from "@/lib/api/browser";
import { cn } from "@/lib/utils";

import { CARD_LINK, HomeCard, Relative } from "./parts";

/**
 * Home's Fleet card: the machines the visitor's own workers run on (GET /v1/machines, every 10 seconds), one per row,
 * with its pills only when something is unusual and three small meters (CPU, memory, free disk), or when it was last
 * heard from when the hub cannot reach it.
 */

function FleetMachine({ machine }: { machine: Machine }) {
  const t = useTranslations("workers.machines");
  const report = machineReport(machine);
  const time = () => <Relative value={machine.last_heartbeat_at!} />;
  const counts = { workers: machine.worker_counts.total, held: machine.slots.held, total: machine.slots.total };
  return (
    <li
      className="flex min-w-0 flex-col gap-2 border-t px-4 py-3 first:border-t-0"
      data-testid="fleet-machine"
      data-machine-key={machine.key}
      data-status={machine.states[0] ?? "healthy"}
    >
      <div className="flex min-w-0 items-center gap-2">
        <Link href={machineHref(machine.key)} className={cn(NAME_LINK, "min-w-0 truncate font-mono text-sm")} title={machine.hostname}>
          {machine.hostname}
        </Link>
        <MachinePills machine={machine} className="ml-auto flex shrink-0 items-center gap-1.5" />
      </div>
      {report === "report" ? (
        <div className="grid grid-cols-3 gap-3">
          <CpuMeter machine={machine} small />
          <MemoryMeter machine={machine} small />
          <DiskMeter machine={machine} small />
        </div>
      ) : (
        <p className="text-xs leading-4 text-fg-subtle [overflow-wrap:anywhere]">
          {machine.last_heartbeat_at ? t.rich("mobileOffline", { ...counts, time }) : t("mobileNever", counts)}
        </p>
      )}
    </li>
  );
}

export function Fleet({ viewer }: { viewer: string | null }) {
  const t = useTranslations("home.fleet");
  const machines = useQuery(machinesQuery(browserApi));
  const mine = machines.data ? myMachines(machines.data.machines, viewer) : null;
  let body: ReactNode;
  if (mine === null && machines.isError) {
    body = (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-4 text-[13px] text-danger" data-testid="fleet-error">
        <span>{t("error")}</span>
        <Button type="button" variant="outline" size="sm" onClick={() => void machines.refetch()}>
          {t("retry")}
        </Button>
      </div>
    );
  } else if (mine === null) {
    body = (
      <LoadingState className="flex flex-col gap-3 px-4 py-3">
        {[0, 1].map((index) => (
          <div key={index} className="flex flex-col gap-1.5">
            <Skeleton className="h-4 w-40 rounded-xs" />
            <Skeleton className="h-[26px] w-full max-w-[298px] rounded-xs" />
          </div>
        ))}
      </LoadingState>
    );
  } else if (mine.length === 0) {
    body = (
      <div className="flex flex-col items-start gap-2 px-4 py-4" data-testid="fleet-empty">
        <p className="text-[13px] leading-[18px] font-medium">{t("emptyTitle")}</p>
        <p className="text-[13px] leading-[18px] text-pretty text-muted-foreground">{t("emptyText")}</p>
        <Button asChild variant="outline" size="sm">
          <Link href={WORKERS_HREF}>
            <Server aria-hidden="true" />
            {t("register")}
          </Link>
        </Button>
      </div>
    );
  } else {
    body = (
      <ul>
        {mine.map((machine) => (
          <FleetMachine key={machine.key} machine={machine} />
        ))}
      </ul>
    );
  }
  return (
    <HomeCard
      title={t("title")}
      action={
        <Link href={WORKERS_HREF} className={CARD_LINK} data-testid="fleet-all">
          {t("all")}
        </Link>
      }
      testId="fleet"
    >
      {body}
    </HomeCard>
  );
}
