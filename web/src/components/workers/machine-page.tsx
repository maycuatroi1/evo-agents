"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { HardDrive, Pause, RefreshCw } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { Ago } from "@/components/data/ago";
import { notify, notifyFailure } from "@/components/feedback/toast";
import { PageHeader } from "@/components/shell/page-header";
import { usePageCrumb } from "@/components/shell/page-crumb";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { NotFoundState, PageSkeleton } from "@/components/states/states";
import { MachinePills } from "@/components/status/machine-status";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import {
  diskLines,
  diskTrend,
  drainableWorkers,
  type MachineDetail,
  updatableWorkers,
} from "@/lib/machine-page";
import { CLEANUP_COMMAND, diskMeter, dockerUnusedGb, offersCleanup } from "@/lib/machines";
import { whoamiQuery } from "@/lib/queries";

import { ConfirmByName } from "./confirm-by-name";
import { HeartbeatStrip } from "./heartbeat-strip";
import { useWorkerFailure, useWorkerWrite } from "./hooks";
import { CleanupButton } from "./machine-needs";
import { MachineHealth, useMachineRange } from "./machine-health";
import { Daemons, Logins, MachineWorkerTable } from "./machine-sections";
import { changeWorker, machineHref, machineQuery, type Worker } from "./queries";
import { updateNowOffer } from "./self-update";
import { setUpdateNow } from "./update-worker";

/**
 * One machine's page (web/DESIGN.md, Machine page): its states, Update all now and Drain all, a note while its disk is
 * low, its health over 1 hour, 24 hours or 7 days, its heartbeat of the last 24 hours, its runtimes, daemons and workers.
 * Everything comes from GET /v1/machines/{key}, refreshed every 10 seconds; the range is kept in the URL.
 */
export function MachinePage({ machineKey, initialError }: { machineKey: string; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("workers.machine");
  const [range] = useMachineRange();
  const state = useHubQuery({ ...machineQuery(browserApi, machineKey, range), placeholderData: keepPreviousData }, initialError, {
    live: true,
  });
  usePageCrumb(machineHref(machineKey), state.status === "success" ? state.data.hostname : null);
  if (state.status === "error" && state.error.status === 404) {
    return <NotFoundState title={t("notFoundTitle")} description={t("notFoundDescription")} />;
  }
  return (
    <QueryView state={state} loading={<PageSkeleton />}>
      {(machine) => <MachineView machine={machine} />}
    </QueryView>
  );
}

export function MachineView({ machine }: { machine: MachineDetail }) {
  const t = useTranslations("workers.machine");
  const format = useFormatter();
  const [range] = useMachineRange();
  const first = machine.workers.reduce<string | null>((min, worker) => (min === null || worker.created_at < min ? worker.created_at : min), null);
  const sub = t("facts", {
    os: machine.os,
    arch: machine.arch,
    workers: machine.worker_counts.total,
    owners: format.list(machine.owners),
    date: first ? format.dateTime(new Date(first), { dateStyle: "medium" }) : "-",
  });
  return (
    <div className="flex min-w-0 flex-col gap-6" data-testid="machine-page" data-machine-key={machine.key}>
      <PageHeader
        title={<span className="font-mono">{machine.hostname}</span>}
        status={<MachinePills machine={machine} />}
        sub={sub}
        actions={<MachineActions machine={machine} />}
      />
      <DiskNote machine={machine} />
      <MachineHealth machine={machine} range={range} />
      <Card data-testid="machine-heartbeat">
        <CardHeader className="sm:grid-cols-[1fr_auto]">
          <CardTitle>
            <h2>{t("heartbeat.title")}</h2>
          </CardTitle>
          <p className="text-sm text-muted-foreground sm:col-start-2 sm:row-start-1 sm:self-center">
            {machine.last_heartbeat_at ? (
              <>
                {t("heartbeat.last")} <Ago value={machine.last_heartbeat_at} never="" />
              </>
            ) : (
              t("heartbeat.never")
            )}
          </p>
        </CardHeader>
        <CardContent>
          <HeartbeatStrip heartbeat={machine.heartbeat} />
        </CardContent>
      </Card>
      <div className="grid min-w-0 gap-4 lg:grid-cols-2">
        <Logins machine={machine} />
        <Daemons machine={machine} />
      </div>
      <MachineWorkerTable machine={machine} />
    </div>
  );
}

/** Update all now and Drain all: each acts on the workers of the machine the visitor may change, and only on them. */
function MachineActions({ machine }: { machine: MachineDetail }) {
  const { data: me } = useQuery(whoamiQuery(browserApi));
  const viewer = me ? { login: me.login, admin: Boolean(me.admin) } : null;
  const updatable = updatableWorkers(machine.workers, viewer, (worker) => updateNowOffer(worker).kind === "ready");
  const drainable = drainableWorkers(machine.workers, viewer);
  const owns = viewer !== null && machine.workers.some((worker) => worker.owner === viewer.login && worker.status !== "revoked");
  return (
    <>
      {owns ? <UpdateAllNow machine={machine} workers={updatable} /> : null}
      {drainable.length > 0 ? <DrainAll machine={machine} workers={drainable} /> : null}
    </>
  );
}

/** Asks every worker of the visitor's on the machine whose daemon runs another commit than nightly to update now. */
function UpdateAllNow({ machine, workers }: { machine: MachineDetail; workers: Worker[] }) {
  const t = useTranslations("workers.machine.actions");
  const failure = useWorkerFailure();
  const write = useWorkerWrite(async (api, ids: number[]) => {
    for (const id of ids) await setUpdateNow(api, id, true);
  });
  const run = async () => {
    try {
      await write.mutateAsync(workers.map((worker) => worker.id));
    } catch (error) {
      notifyFailure(t("updateAll"), failure(error));
      return;
    }
    notify({ tone: "success", text: t("updateAsked", { count: workers.length, name: machine.hostname }) });
  };
  return (
    <Button
      type="button"
      variant="outline"
      onClick={() => void run()}
      busy={write.isPending}
      disabled={workers.length === 0}
      title={workers.length === 0 ? t("updateNone") : undefined}
      data-testid="machine-update-all"
      data-count={workers.length}
    >
      <RefreshCw aria-hidden="true" />
      {t("updateAll")}
    </Button>
  );
}

/** Drains every worker of the machine the visitor may drain, once its hostname is typed out. */
function DrainAll({ machine, workers }: { machine: MachineDetail; workers: Worker[] }) {
  const t = useTranslations("workers.machine.actions");
  const failure = useWorkerFailure();
  const [confirming, setConfirming] = useState(false);
  const write = useWorkerWrite(async (api, ids: number[]) => {
    for (const id of ids) await changeWorker(api, id, "drain");
  });
  const ids = workers.map((worker) => worker.id);
  const run = async () => {
    try {
      await write.mutateAsync(ids);
    } catch (error) {
      const failed = failure(error);
      if (failed.status === 404 || failed.status === 409) {
        setConfirming(false);
        notifyFailure(t("drainAll"), failed);
      }
      return;
    }
    setConfirming(false);
    notify({ tone: "success", text: t("drained", { count: ids.length, name: machine.hostname }) });
  };
  return (
    <>
      <Button
        type="button"
        variant="outline"
        onClick={() => {
          write.reset();
          setConfirming(true);
        }}
        data-testid="machine-drain-all"
        data-count={ids.length}
      >
        <Pause aria-hidden="true" />
        {t("drainAll")}
      </Button>
      <ConfirmByName
        open={confirming}
        onOpenChange={setConfirming}
        name={machine.hostname}
        icon={Pause}
        tone="warning"
        title={t("drainTitle", { name: machine.hostname })}
        description={<p>{t("drainText", { count: ids.length })}</p>}
        confirmLabel={t("drainConfirm")}
        pendingLabel={t("drainPending")}
        pending={write.isPending}
        error={write.isError && confirming ? failure(write.error) : null}
        onConfirm={() => void run()}
        testId="drain-machine-dialog"
      />
    </>
  );
}

/**
 * The amber note while its disk is low (no runs, or low soon): how much is free, where runs stop and start again, when
 * it gets there at the last day's rate, what Docker keeps unused, and the command that frees it, to run on the machine
 * itself. The hub never runs it.
 */
function DiskNote({ machine }: { machine: MachineDetail }) {
  const t = useTranslations("workers.machine.disk");
  const format = useFormatter();
  const disk = diskMeter(machine);
  const noRuns = machine.states.includes("no_runs_disk");
  if (!disk || !(noRuns || machine.states.includes("disk_low_soon"))) return null;
  const gb = (value: number, digits = 1) => format.number(value, { maximumFractionDigits: digits, minimumFractionDigits: digits });
  const lines = diskLines(machine.disk);
  const trend = diskTrend(machine.samples, machine.disk);
  const unused = dockerUnusedGb(machine.disk);
  const days = trend?.reserveInMs != null ? trend.reserveInMs / 86_400_000 : null;
  const sentences = [
    disk.totalGb === null ? t("free", { free: gb(disk.freeGb) }) : t("freeOf", { free: gb(disk.freeGb), total: gb(disk.totalGb, 0) }),
    lines
      ? lines.resumeGb !== null
        ? t("rule", { reserve: gb(lines.reserveGb, 0), resume: gb(lines.resumeGb, 0), workers: machine.worker_counts.total })
        : t("ruleNoResume", { reserve: gb(lines.reserveGb, 0), workers: machine.worker_counts.total })
      : null,
    !noRuns && lines && days !== null
      ? days >= 1
        ? t("etaDays", { reserve: gb(lines.reserveGb, 0), count: Math.round(days) })
        : t("etaHours", { reserve: gb(lines.reserveGb, 0), count: Math.max(Math.round(days * 24), 1) })
      : null,
    unused !== null && unused >= 0.1 ? t("docker", { unused: gb(unused) }) : null,
  ].filter(Boolean);
  return (
    <div
      role="note"
      className="flex min-w-0 flex-col gap-3 rounded-md border border-attention/40 bg-attention-soft px-4 py-3 text-sm"
      data-testid="machine-disk-note"
    >
      <div className="flex min-w-0 items-start gap-2.5">
        <HardDrive className="mt-0.5 size-4 shrink-0 text-attention" aria-hidden="true" />
        <p className="min-w-0 text-pretty">
          <b className="font-semibold">{noRuns ? t("titleNoRuns") : t("titleLowSoon")}</b> {sentences.join(" ")}
        </p>
      </div>
      {offersCleanup(machine.disk) ? (
        <div className="flex min-w-0 flex-wrap items-center gap-2 pl-6.5">
          <code className="min-w-0 rounded-xs border bg-card px-2 py-1 font-mono text-xs [overflow-wrap:anywhere]" data-testid="machine-cleanup-command">
            {CLEANUP_COMMAND}
          </code>
          <CleanupButton machine={machine} />
        </div>
      ) : null}
    </div>
  );
}
