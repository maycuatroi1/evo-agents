"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import { Ago } from "@/components/data/ago";
import { Identifier, NAME_LINK } from "@/components/data/identifier";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { loginRows, type MachineDetail, machineWorkerOrder } from "@/lib/machine-page";
import { cn } from "@/lib/utils";

import { ChipList } from "./badges";
import { machineWorkersHref, WorkerState } from "./machine-workers";
import { KNOWN_RUNTIMES } from "./model";
import { workerHref } from "./queries";
import { nightlyCommit, shortCommit } from "./self-update";

/** How many workers the machine page's table lists before "Show all N workers". */
export const PAGE_WORKERS = 10;

/** Runtimes and logins: per runtime, how many of its workers are signed in, on the hub's lease, signed out or unknown. */
export function Logins({ machine }: { machine: MachineDetail }) {
  const t = useTranslations("workers.machine.logins");
  const rows = loginRows(machine.logins);
  return (
    <Card className="min-w-0" data-testid="machine-logins">
      <CardHeader>
        <CardTitle>
          <h2>{t("title")}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("none")}</p>
        ) : (
          <ul className="flex flex-col divide-y text-sm">
            {rows.map((row) => {
              const parts = [
                row.leased > 0 ? t("leased", { count: row.leased }) : null,
                row.signedOut > 0 ? t("signedOut", { count: row.signedOut }) : null,
                row.unknown > 0 ? t("unknown", { count: row.unknown }) : null,
              ].filter(Boolean);
              return (
                <li key={row.runtime} className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 py-2 first:pt-0 last:pb-0" data-runtime={row.runtime}>
                  <div className="flex min-w-0 flex-col">
                    <span className="font-medium">{KNOWN_RUNTIMES[row.runtime] ?? row.runtime}</span>
                    {parts.length > 0 ? (
                      <span className={cn("text-xs", row.signedOut > 0 ? "text-attention" : "text-muted-foreground")}>{parts.join(", ")}</span>
                    ) : null}
                  </div>
                  <span className="text-xs text-muted-foreground tabular-nums">{t("signedIn", { ok: row.ok, total: row.total })}</span>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

/** Daemons: each version its workers run, with its commit, whether that is nightly, and how many workers run it. */
export function Daemons({ machine }: { machine: MachineDetail }) {
  const t = useTranslations("workers.machine.daemons");
  const nightly = machine.workers.map((worker) => nightlyCommit(worker)).find((commit) => commit !== null) ?? null;
  return (
    <Card className="min-w-0" data-testid="machine-daemons">
      <CardHeader>
        <CardTitle>
          <h2>{t("title")}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {machine.daemons.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t("none")}</p>
        ) : (
          <ul className="flex flex-col divide-y text-sm">
            {machine.daemons.map((daemon) => (
              <li
                key={`${daemon.agent_version}-${daemon.agent_commit ?? ""}`}
                className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2 first:pt-0 last:pb-0"
              >
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <Identifier value={daemon.agent_version} />
                  {daemon.agent_commit ? <span className="font-mono text-xs text-muted-foreground">{shortCommit(daemon.agent_commit)}</span> : null}
                  {nightly && daemon.agent_commit ? (
                    <span className={cn("text-xs", daemon.agent_commit === nightly ? "text-muted-foreground" : "text-attention")}>
                      {daemon.agent_commit === nightly ? t("nightly") : t("behind")}
                    </span>
                  ) : null}
                </div>
                <span className="text-xs text-muted-foreground tabular-nums">{t("workers", { count: daemon.workers })}</span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

const HEAD = "h-8 bg-surface-sunken px-3 text-xs font-medium text-muted-foreground first:pl-4 last:pr-4";
const CELL = "h-10 px-3 py-1.5 text-muted-foreground first:pl-4 last:pr-4";

/** Workers on this machine: those holding runs first, the first PAGE_WORKERS of them, then a link to all of them. */
export function MachineWorkerTable({ machine }: { machine: MachineDetail }) {
  const t = useTranslations("workers.machine.workers");
  const tWorkers = useTranslations("workers");
  const workers = machineWorkerOrder(machine.workers);
  const shown = workers.slice(0, PAGE_WORKERS);
  return (
    <section aria-labelledby="machine-workers-title" className="flex min-w-0 flex-col gap-3" data-testid="machine-page-workers">
      <h2 id="machine-workers-title" className="text-[15px] leading-[22px] font-semibold">
        {t("title")}
        <span className="ml-2 font-normal text-muted-foreground tabular-nums">{workers.length}</span>
      </h2>
      <div className="min-w-0 overflow-hidden rounded-md border bg-card">
        <Table scrollLabel={t("title")} className="text-[13px] leading-[18px]">
          <TableCaption className="sr-only">{t("caption", { name: machine.hostname })}</TableCaption>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className={HEAD}>{t("worker")}</TableHead>
              <TableHead className={HEAD}>{t("status")}</TableHead>
              <TableHead className={cn(HEAD, "text-right")}>{t("slots")}</TableHead>
              <TableHead className={cn(HEAD, "max-md:hidden")}>{t("daemon")}</TableHead>
              <TableHead className={cn(HEAD, "max-md:hidden")}>{t("projects")}</TableHead>
              <TableHead className={cn(HEAD, "text-right max-sm:hidden")}>{t("heartbeat")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {shown.map((worker) => (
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
                <TableCell className={cn(CELL, "max-md:hidden")}>
                  <Identifier value={worker.agent_version} />
                </TableCell>
                <TableCell className={cn(CELL, "text-xs max-md:hidden")}>
                  <ChipList items={worker.projects} empty="-" compact />
                </TableCell>
                <TableCell className={cn(CELL, "text-right text-xs max-sm:hidden")}>
                  <Ago value={worker.last_heartbeat_at} never={tWorkers("never")} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        {workers.length > shown.length ? (
          <div className="border-t px-4 py-2.5 text-[13px]">
            <Link href={machineWorkersHref(machine)} className="text-brand hover:underline" data-testid="machine-page-show-all">
              {t("showAll", { count: workers.length })}
            </Link>
          </div>
        ) : null}
      </div>
    </section>
  );
}
