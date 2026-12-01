"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { Fragment, useState } from "react";

import { Ago } from "@/components/data/ago";
import { NAME_LINK } from "@/components/data/identifier";
import { CpuMeter, DiskMeter, MemoryMeter, SlotsMeter } from "@/components/data/machine-meter";
import { MachinePills } from "@/components/status/machine-status";
import { Table, TableBody, TableCaption, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useIsMobile } from "@/hooks/use-mobile";
import { isReached, machineReport } from "@/lib/machines";
import { cn } from "@/lib/utils";

import { MachineWorkers } from "./machine-workers";
import { type Machine, machineHref, type Worker } from "./queries";

const HEAD = "h-9 bg-surface-sunken px-3 text-xs font-medium text-muted-foreground first:pl-4 last:pr-4";
const CELL = "h-14 px-3 py-2 align-middle text-muted-foreground first:pl-4 last:pr-4";
/** A meter's cell: its caption goes under the figure when the column is narrow. */
const METER_CELL = cn(CELL, "whitespace-normal");

/** What a row says instead of its meters: how old its figures are, or that its daemons send none. */
function NoFigures({ machine }: { machine: Machine }) {
  const t = useTranslations("workers.machines");
  const format = useFormatter();
  const report = machineReport(machine);
  const silent = !machine.cpu && !machine.memory && !machine.disk;
  const health =
    machine.versions.length === 1 ? t("noHealth", { version: machine.versions[0]! }) : t("noHealthAny");
  return (
    <span className="text-xs leading-4 whitespace-normal text-fg-subtle" data-testid="machine-no-figures">
      {report === "offline" && machine.last_heartbeat_at
        ? `${t("noReportSince", { date: format.dateTime(new Date(machine.last_heartbeat_at), { dateStyle: "medium" }) })}${silent ? ` ${health}` : ""}`
        : health}
    </span>
  );
}

function hostLine(machine: Machine, t: ReturnType<typeof useTranslations<"workers.machines">>) {
  return t("hostLine", { os: machine.os, arch: machine.arch, owners: machine.owners.join(", ") });
}

function MachineRow({ machine, workers, open, onToggle }: { machine: Machine; workers: Worker[]; open: boolean; onToggle: () => void }) {
  const t = useTranslations("workers.machines");
  const tWorkers = useTranslations("workers");
  const report = machineReport(machine);
  const line = hostLine(machine, t);
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <Fragment>
      <TableRow data-machine-key={machine.key} data-machine-name={machine.hostname} data-needs-you={machine.needs_you || undefined}>
        <TableCell className={CELL}>
          <div className="flex max-w-64 min-w-0 items-center gap-2">
            <button
              type="button"
              aria-expanded={open}
              aria-label={open ? t("collapse", { name: machine.hostname }) : t("expand", { name: machine.hostname })}
              onClick={onToggle}
              className="inline-grid size-7 shrink-0 cursor-pointer place-items-center rounded-sm text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
              data-testid="machine-expand"
            >
              <Chevron className="size-4" aria-hidden="true" />
            </button>
            <div className="flex min-w-0 flex-col">
              <Link href={machineHref(machine.key)} className={cn(NAME_LINK, "truncate font-mono text-[13px]")} title={machine.hostname}>
                {machine.hostname}
              </Link>
              <span className="truncate text-xs leading-4 text-fg-subtle" title={line}>
                {line}
              </span>
            </div>
          </div>
        </TableCell>
        <TableCell className={CELL}>
          <MachinePills machine={machine} />
        </TableCell>
        <TableCell className={CELL}>
          <SlotsMeter machine={machine} />
        </TableCell>
        {report === "report" ? (
          <>
            <TableCell className={METER_CELL}>
              <CpuMeter machine={machine} />
            </TableCell>
            <TableCell className={METER_CELL}>
              <MemoryMeter machine={machine} />
            </TableCell>
            <TableCell className={METER_CELL}>
              <DiskMeter machine={machine} />
            </TableCell>
          </>
        ) : (
          <TableCell className={CELL} colSpan={3}>
            <NoFigures machine={machine} />
          </TableCell>
        )}
        <TableCell className={CELL}>
          <span className="tabular-nums text-foreground">{machine.worker_counts.total}</span>
          <div className="text-xs leading-4 text-fg-subtle">
            {machine.versions.length === 1 ? machine.versions[0] : t("versions", { count: machine.versions.length })}
          </div>
        </TableCell>
        <TableCell className={cn(CELL, "text-right text-xs", !isReached(machine) && machine.last_heartbeat_at && "text-danger")}>
          <Ago value={machine.last_heartbeat_at} never={tWorkers("never")} />
        </TableCell>
      </TableRow>
      {open ? (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={8} className="bg-background px-3 pt-0 pb-3 pl-14 whitespace-normal">
            {/* Sized by the row's columns, not by the inner table, which scrolls on its own when wider. */}
            <div className="w-0 min-w-full">
              <MachineWorkers machine={machine} workers={workers} />
            </div>
          </TableCell>
        </TableRow>
      ) : null}
    </Fragment>
  );
}

/** A machine as a phone lists it: its name and pills, one line of counts, and three small meters. */
function MachineItem({ machine }: { machine: Machine }) {
  const t = useTranslations("workers.machines");
  const report = machineReport(machine);
  const time = () => <Ago value={machine.last_heartbeat_at} never="" />;
  const counts = { workers: machine.worker_counts.total, held: machine.slots.held, total: machine.slots.total, time };
  const meta =
    report === "report"
      ? t.rich("mobileMeta", counts)
      : machine.last_heartbeat_at
        ? t.rich("mobileOffline", counts)
        : t("mobileNever", { workers: counts.workers });
  return (
    <li className="relative flex flex-col gap-1.5 px-4 py-3 transition-colors hover:bg-accent" data-machine-key={machine.key} data-machine-name={machine.hostname}>
      <div className="flex min-w-0 items-center gap-2">
        <Link
          href={machineHref(machine.key)}
          className={cn(
            NAME_LINK,
            "min-w-0 truncate font-mono text-sm after:absolute after:inset-0 after:content-[''] focus-visible:outline-none",
            "focus-visible:after:outline-2 focus-visible:after:-outline-offset-2 focus-visible:after:outline-ring",
          )}
          title={machine.hostname}
        >
          {machine.hostname}
        </Link>
        <MachinePills machine={machine} className="ml-auto flex shrink-0 items-center gap-1.5" />
      </div>
      <p className="truncate text-xs leading-4 text-fg-subtle">{meta}</p>
      {report === "report" ? (
        <div className="grid grid-cols-3 gap-3">
          <CpuMeter machine={machine} small />
          <MemoryMeter machine={machine} small />
          <DiskMeter machine={machine} small />
        </div>
      ) : null}
    </li>
  );
}

/**
 * The Machines view's table (web/DESIGN.md, Machines view): one row per machine, those that need a person first as
 * the hub orders them, each opening to the workers on it. Under 768 px, a list of machines with three small meters.
 */
export function MachinesTable({ machines, groups }: { machines: Machine[]; groups: Map<string, Worker[]> }) {
  const t = useTranslations("workers.machines");
  const phone = useIsMobile();
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const toggle = (key: string) =>
    setOpen((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  if (phone) {
    return (
      <ul role="list" aria-label={t("caption")} className="flex flex-col divide-y" data-testid="machines-table" data-layout="list">
        {machines.map((machine) => (
          <MachineItem key={machine.key} machine={machine} />
        ))}
      </ul>
    );
  }
  const columns = ["machine", "status", "slots", "cpu", "memory", "disk", "workers", "heartbeat"] as const;
  return (
    <div data-testid="machines-table" data-layout="table">
      <Table scrollLabel={t("caption")} className="min-w-[960px] text-[13px] leading-[18px]">
        <TableCaption className="sr-only">{t("caption")}</TableCaption>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            {columns.map((column) => (
              <TableHead key={column} className={cn(HEAD, column === "heartbeat" && "text-right")}>
                {t(`columns.${column}`)}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {machines.map((machine) => (
            <MachineRow
              key={machine.key}
              machine={machine}
              workers={groups.get(machine.key) ?? []}
              open={open.has(machine.key)}
              onToggle={() => toggle(machine.key)}
            />
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
