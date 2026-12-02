"use client";

import { useQuery } from "@tanstack/react-query";
import { Copy, Power, RefreshCwOff } from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { type ReactNode, useState } from "react";

import { Ago } from "@/components/data/ago";
import { NAME_LINK, useClipboard } from "@/components/data/identifier";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { daysSince, MACHINE_LOOKS } from "@/components/status/machine-status";
import { TONE_TEXT } from "@/components/status/status-badge";
import { Button } from "@/components/ui/button";
import { useNow } from "@/hooks/use-now";
import { browserApi } from "@/lib/api/browser";
import { CLEANUP_COMMAND, diskMeter, dockerUnusedGb, memoryMeter, type NeedItem, revocableWorkers } from "@/lib/machines";
import { whoamiQuery } from "@/lib/queries";
import { cn } from "@/lib/utils";

import { ConfirmByName } from "./confirm-by-name";
import { useWorkerFailure, useWorkerWrite } from "./hooks";
import { changeWorker, type Machine, machineHref, type Worker, workerHref } from "./queries";

type MachineNeedItem = Extract<NeedItem, { kind: "machine" }>;
type WorkerNeedItem = Extract<NeedItem, { kind: "worker" }>;

function useGb() {
  const format = useFormatter();
  return (value: number, digits = 1) => format.number(value, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

/** Copies the command that frees the disk Docker keeps, to run on the machine itself. */
export function CleanupButton({ machine }: { machine: Machine }) {
  const t = useTranslations("workers.machines.needs");
  const { copy } = useClipboard(CLEANUP_COMMAND, null, { copied: t("copied", { name: machine.hostname }) });
  return (
    <Button type="button" variant="outline" size="sm" onClick={() => void copy()} data-testid="need-cleanup">
      <Copy aria-hidden="true" />
      {t("cleanup")}
    </Button>
  );
}

/** Revokes the workers of a machine silent for 7 days that the visitor may revoke, once its hostname is typed out. */
function RevokeButton({ machine, workers }: { machine: Machine; workers: Worker[] }) {
  const t = useTranslations("workers.machines.needs");
  const failure = useWorkerFailure();
  const [confirming, setConfirming] = useState(false);
  const write = useWorkerWrite(async (api, ids: number[]) => {
    for (const id of ids) await changeWorker(api, id, "revoke");
  });
  const ids = workers.map((worker) => worker.id);
  const run = async () => {
    try {
      await write.mutateAsync(ids);
    } catch (error) {
      const failed = failure(error);
      if (failed.status === 404 || failed.status === 409) {
        setConfirming(false);
        notifyFailure(t("revoke"), failed);
      }
      return;
    }
    setConfirming(false);
    notify({ tone: "success", text: t("revoked", { count: ids.length, name: machine.hostname }) });
  };
  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="text-danger hover:text-danger"
        onClick={() => {
          write.reset();
          setConfirming(true);
        }}
        disabled={ids.length === 0}
        data-testid="need-revoke"
      >
        <Power aria-hidden="true" />
        {t("revoke")}
      </Button>
      <ConfirmByName
        open={confirming}
        onOpenChange={setConfirming}
        name={machine.hostname}
        icon={Power}
        tone="danger"
        title={t("revokeTitle", { name: machine.hostname })}
        description={<p>{t("revokeText", { count: ids.length })}</p>}
        confirmLabel={t("revokeConfirm")}
        pendingLabel={t("revokePending")}
        pending={write.isPending}
        error={write.isError && confirming ? failure(write.error) : null}
        onConfirm={() => void run()}
        testId="revoke-machine-dialog"
      />
    </>
  );
}

/** One item: its icon in the state's tone, the name with what is wrong, one line of what to do, and the action. */
function NeedRow({ icon, tone, head, line, action, testId }: { icon: ReactNode; tone: string; head: ReactNode; line: ReactNode; action: ReactNode; testId: string }) {
  return (
    <li className="flex flex-wrap items-start gap-x-3 gap-y-2 border-t px-4 py-3" data-testid={testId}>
      <span className={cn("mt-0.5 shrink-0", tone)}>{icon}</span>
      <div className="min-w-0 flex-1 basis-56 text-[13px] leading-[18px]">
        <div className="[overflow-wrap:anywhere]">{head}</div>
        <div className="text-xs leading-4 text-muted-foreground">{line}</div>
      </div>
      <div className="shrink-0 max-md:pl-7">{action}</div>
    </li>
  );
}

function MachineNeed({ item, workers }: { item: MachineNeedItem; workers: Worker[] }) {
  const t = useTranslations("workers.machines.needs");
  const { data: me } = useQuery(whoamiQuery(browserApi));
  // The hub revokes a worker for its owner or a hub admin only; a machine shared with the visitor gets Open machine.
  const revocable = revocableWorkers(workers, me ?? null);
  const format = useFormatter();
  const gb = useGb();
  const now = useNow(item.state === "offline_long");
  const { machine, state } = item;
  const look = MACHINE_LOOKS[state];
  const disk = diskMeter(machine);
  const memory = memoryMeter(machine);
  const reserve = disk?.reserveGb ?? null;
  let figure: ReactNode = null;
  if ((state === "no_runs_disk" || state === "disk_low_soon") && disk) {
    const free =
      disk.totalGb === null
        ? t("diskFigureNoTotal", { free: gb(disk.freeGb) })
        : t("diskFigure", { free: gb(disk.freeGb), total: gb(disk.totalGb, 0) });
    // What the cleanup command would free, when its daemon says (web/DESIGN.md, Machine page).
    const unused = dockerUnusedGb(machine.disk);
    figure = unused !== null && unused >= 0.1 ? `${free} ${t("dockerKeeps", { unused: gb(unused) })}` : free;
  } else if (state === "held_memory" && memory) {
    const stall = machine.memory?.stall_pct;
    figure =
      typeof stall === "number"
        ? t("memoryFigure", { pct: Math.round(memory.pct), stall: Math.round(stall) })
        : t("memoryFigureNoStall", { pct: Math.round(memory.pct) });
  }
  const days = daysSince(machine.last_heartbeat_at, now) ?? 7;
  const date = machine.last_heartbeat_at ? format.dateTime(new Date(machine.last_heartbeat_at), { dateStyle: "medium" }) : "-";
  const time = () => <Ago value={machine.last_heartbeat_at} never="-" />;
  const line =
    state === "offline_long"
      ? t("line.offline_long", { date, version: machine.versions.join(", ") || "-" })
      : state === "offline"
        ? t.rich("line.offline", { time })
        : state === "no_runs_disk" || state === "disk_low_soon"
          ? t(`line.${state}`, { reserve: reserve === null ? "-" : gb(reserve, 0), workers: item.workers })
          : t(`line.${state as "held_memory" | "quarantined" | "not_ready"}`);
  const head = (
    <>
      <Link href={machineHref(machine.key)} className={cn(NAME_LINK, "font-mono")}>
        {machine.hostname}
      </Link>
      <span className="text-muted-foreground">{t(`head.${state as "offline"}`, { days })}</span>
      {figure ? <span className="tabular-nums">{figure}</span> : null}
    </>
  );
  const action =
    item.action === "cleanup" ? (
      <CleanupButton machine={machine} />
    ) : item.action === "revoke" && revocable.length > 0 ? (
      <RevokeButton machine={machine} workers={revocable} />
    ) : (
      <Button asChild variant="outline" size="sm">
        <Link href={machineHref(machine.key)}>{t("openMachine")}</Link>
      </Button>
    );
  return (
    <NeedRow
      icon={<look.icon className="size-4" aria-hidden="true" />}
      tone={TONE_TEXT[look.tone]}
      head={head}
      line={line}
      action={action}
      testId="need-machine"
    />
  );
}

function WorkerNeed({ item }: { item: WorkerNeedItem }) {
  const t = useTranslations("workers.machines.needs");
  const version = item.worker?.agent_version ?? "-";
  return (
    <NeedRow
      icon={<RefreshCwOff className="size-4" aria-hidden="true" />}
      tone={TONE_TEXT.attention}
      head={
        <>
          <Link href={workerHref(item.need.id)} className={cn(NAME_LINK, "font-mono")}>
            {item.need.name}
          </Link>
          <span className="text-muted-foreground">{t("head.worker")}</span>
        </>
      }
      line={t(`line.${item.need.reason}`, { version, host: item.hostname })}
      action={
        <Button asChild variant="outline" size="sm">
          <Link href={workerHref(item.need.id)}>{t("openWorker")}</Link>
        </Button>
      }
      testId="need-worker"
    />
  );
}

/**
 * Needs you, at the top of the Workers page (web/DESIGN.md, Machines view): each machine in a state a person acts on,
 * once, with its first such state and the one thing to do, then each worker that cannot update itself. Nothing at all
 * while every machine is fine.
 */
export function NeedsYou({ items, groups }: { items: NeedItem[]; groups: Map<string, Worker[]> }) {
  const t = useTranslations("workers.machines.needs");
  if (items.length === 0) return null;
  return (
    <section aria-labelledby="needs-you-title" className="overflow-hidden rounded-md border bg-card shadow-raised" data-testid="needs-you">
      <div className="flex items-center gap-2.5 px-4 py-3">
        <h2 id="needs-you-title" className="text-[15px] leading-[22px] font-semibold">
          {t("title")}
        </h2>
        <span className="inline-flex h-[22px] items-center rounded-full bg-attention-soft px-2 text-xs font-medium text-attention tabular-nums" data-testid="needs-you-count">
          {items.length}
        </span>
      </div>
      <ul>
        {items.map((item) =>
          item.kind === "machine" ? (
            <MachineNeed key={item.key} item={item} workers={groups.get(item.machine.key) ?? []} />
          ) : (
            <WorkerNeed key={item.key} item={item} />
          ),
        )}
      </ul>
    </section>
  );
}
