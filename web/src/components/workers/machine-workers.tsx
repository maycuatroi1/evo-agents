"use client";

import type { Route } from "next";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { Ago } from "@/components/data/ago";
import { Identifier, NAME_LINK } from "@/components/data/identifier";
import { StatusBadge } from "@/components/status/status-badge";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

import { readRuntimes, workerView } from "./model";
import { NotReadyBadge } from "./pool-badges";
import { machineHref, type Machine, type Worker, workerHref, WORKERS_HREF } from "./queries";
import { UpdateBadge } from "./update-badge";

/** How many workers an expanded row lists before "Show all N workers". */
export const INNER_WORKERS = 5;

/**
 * The Workers view searching for a machine's key: every live worker on it. The key, not the hostname, so "gpu1" does
 * not also list the workers of "gpu10" (a worker without a machine key has its hostname as the key).
 */
export function machineWorkersHref(machine: Pick<Machine, "key">): Route {
  return `${WORKERS_HREF}?${new URLSearchParams({ view: "workers", q: machine.key })}` as Route;
}

/**
 * An idle worker's state: a dash drawn by CSS, so the text of `worker-status` stays "Idle" for screen readers and for
 * scripts reading it.
 */
export function QuietIdle() {
  const t = useTranslations("status.worker");
  return (
    <span data-testid="worker-status" data-status="idle">
      <span className="sr-only">{t("idle")}</span>
      <span className="text-xs text-fg-subtle before:content-['-']" aria-hidden="true" />
    </span>
  );
}

/**
 * A worker's state in the machine's row: its runs while busy, and only what is unusual otherwise. An idle worker
 * shows a dash, with "Idle" for screen readers, so the green pill does not repeat on every healthy row.
 */
export function WorkerState({ worker }: { worker: Worker }) {
  const t = useTranslations("workers.machines.states");
  const view = workerView(worker);
  const up = view === "idle" || view === "busy" || view === "draining";
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {view === "idle" ? (
        <QuietIdle />
      ) : (
        <StatusBadge kind="worker" status={view} label={view === "busy" ? t("busy", { runs: worker.held_runs }) : undefined} />
      )}
      <NotReadyBadge ready={!up || worker.ready} reason={worker.ready_reason} />
      <UpdateBadge worker={worker} />
    </span>
  );
}

const HEAD = "h-8 bg-surface-sunken px-3 text-xs font-medium text-muted-foreground first:pl-4 last:pr-4";
const CELL = "h-10 px-3 py-1.5 text-muted-foreground first:pl-4 last:pr-4";

/** The workers of an expanded machine row, the first few of them, with a link to all of them and to the machine. */
export function MachineWorkers({ machine, workers }: { machine: Machine; workers: Worker[] }) {
  const t = useTranslations("workers.machines.inner");
  const tWorkers = useTranslations("workers");
  const shown = workers.slice(0, INNER_WORKERS);
  return (
    <div className="overflow-hidden rounded-md border bg-card" data-testid="machine-workers">
      <Table scrollLabel={t("caption", { name: machine.hostname })} className="text-[13px] leading-[18px]">
        <TableCaption className="sr-only">{t("caption", { name: machine.hostname })}</TableCaption>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className={HEAD}>{t("worker")}</TableHead>
            <TableHead className={HEAD}>{t("status")}</TableHead>
            <TableHead className={cn(HEAD, "text-right")}>{t("slots")}</TableHead>
            <TableHead className={HEAD}>{t("daemon")}</TableHead>
            <TableHead className={HEAD}>{t("runtimes")}</TableHead>
            <TableHead className={cn(HEAD, "text-right")}>{t("heartbeat")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {shown.map((worker) => {
            const runtimes = readRuntimes(worker.runtimes)
              .filter((runtime) => runtime.available !== false)
              .map((runtime) => runtime.name);
            return (
              <TableRow key={worker.id} data-worker-name={worker.name}>
                <TableCell className={CELL}>
                  <Link href={workerHref(worker.id)} className={cn(NAME_LINK, "font-mono text-[13px] font-normal")}>
                    {worker.name}
                  </Link>
                </TableCell>
                <TableCell className={CELL}>
                  <WorkerState worker={worker} />
                </TableCell>
                <TableCell className={cn(CELL, "text-right font-mono text-xs tabular-nums")}>
                  {worker.held_runs} / {worker.slots}
                </TableCell>
                <TableCell className={CELL}>
                  <Identifier value={worker.agent_version} />
                </TableCell>
                <TableCell className={cn(CELL, "text-xs")}>
                  {runtimes.length > 0 ? runtimes.join(", ") : <span className="text-fg-subtle">{t("noReport")}</span>}
                </TableCell>
                <TableCell className={cn(CELL, "text-right text-xs")}>
                  <Ago value={worker.last_heartbeat_at} never={tWorkers("never")} />
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      <div className="flex flex-wrap gap-x-4 gap-y-1 border-t px-4 py-2.5 text-[13px]">
        {workers.length > shown.length ? (
          <Link href={machineWorkersHref(machine)} className="text-brand hover:underline" data-testid="machine-show-all">
            {t("showAll", { count: workers.length })}
          </Link>
        ) : null}
        <Link href={machineHref(machine.key)} className="text-brand hover:underline" data-testid="machine-open">
          {t("open", { name: machine.hostname })}
        </Link>
      </div>
    </div>
  );
}
