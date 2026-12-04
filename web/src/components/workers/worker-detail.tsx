"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Ban,
  CircleCheck,
  CircleHelp,
  CircleMinus,
  Pause,
  Play,
  Power,
  ShieldAlert,
  ShieldOff,
  TriangleAlert,
  WifiOff,
} from "lucide-react";
import Link from "next/link";
import { useFormatter, useTranslations } from "next-intl";
import { type ReactNode, useState } from "react";

import { notify, notifyFailure } from "@/components/feedback/toast";
import { WorkerRuns } from "@/components/runs/worker-runs";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { NotFoundState, PageSkeleton } from "@/components/states/states";
import { StatusBadge } from "@/components/status/status-badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { NAME_LINK } from "@/components/data/identifier";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";
import { whoamiQuery } from "@/lib/queries";

import { ChipList } from "./badges";
import { BrowserLine } from "./browser-line";
import { CheckoutList } from "./checkout-list";
import { ConfirmByName } from "./confirm-by-name";
import { DispatchFromSwitch } from "./dispatch-from-switch";
import { useWorkerFailure, useWorkerWrite } from "./hooks";
import { dispatchKey, readRuntimes, type RuntimeInfo, workerView } from "./model";
import { Note } from "./note";
import {
  changeWorker,
  poolHref,
  type Worker,
  type WorkerAction,
  workerQuery,
} from "./queries";
import { SectionCard } from "./section-card";
import { UpdateNotes, VersionCard } from "./version-card";
import { WorkerHeartbeat } from "./worker-heartbeat";
import { WorkerSettings } from "./worker-settings";
import { WorkerSharing } from "./worker-sharing";

/**
 * One worker: its runtimes and browser (Install browser for its owner), scope, checkouts and version, the last 24 hours of heartbeats as the hub recorded them, a link to its machine, its latest runs, drain, resume
 * and revoke, and, for its owner, whom it is shared with and what its doctor found, its settings with the version
 * lock and the switch that keeps it to runs dispatched from the web.
 */
export function WorkerDetail({ id, initialError }: { id: number; initialError: ApiErrorInfo | null }) {
  const t = useTranslations("workers.detail");
  // The page's main query: the top bar says from it whether the page is current (every 10 seconds).
  const state = useHubQuery(workerQuery(browserApi, id), initialError, { live: true });
  if (state.status === "error" && state.error.status === 404) {
    return <NotFoundState title={t("notFoundTitle")} description={t("notFoundDescription")} />;
  }
  return (
    <QueryView state={state} loading={<PageSkeleton />}>
      {(worker) => <WorkerPage worker={worker} />}
    </QueryView>
  );
}

function WorkerPage({ worker }: { worker: Worker }) {
  const t = useTranslations("workers.detail");
  const format = useFormatter();
  const { data: me } = useQuery(whoamiQuery(browserApi));
  const view = workerView(worker);
  const isOwner = me?.login === worker.owner;
  const registered = format.dateTime(new Date(worker.created_at), { dateStyle: "medium" });

  return (
    <div className="flex flex-col gap-6" data-testid="worker-detail" data-worker-id={worker.id}>
      <PageHeader
        title={worker.name}
        status={<StatusBadge kind="worker" status={view} size="lg" />}
        sub={t("facts", {
          os: worker.os,
          arch: worker.arch,
          hostname: worker.hostname,
          owner: worker.owner,
          version: worker.agent_version,
          date: registered,
        })}
        actions={<WorkerActions worker={worker} isOwner={isOwner} />}
      />
      <StatusNote worker={worker} isOwner={isOwner} admin={Boolean(me?.admin)} />
      {/* Scope beside its runtimes and version, so the three facts cards end level whatever the width. */}
      <div className="grid gap-4 lg:grid-cols-2">
        <Scope worker={worker} isOwner={isOwner} className="lg:row-span-2" />
        <Runtimes worker={worker} isOwner={isOwner} />
        <VersionCard worker={worker} isOwner={isOwner} />
      </div>
      <Card data-testid="worker-runs">
        <CardHeader className="sm:grid-cols-[1fr_auto]">
          <CardTitle>
            <h2>{t("runs.title")}</h2>
          </CardTitle>
          <p className="text-sm text-muted-foreground tabular-nums sm:col-start-2 sm:row-start-1 sm:self-center">
            {t("runs.held", { held: worker.held_runs, free: Math.max(worker.slots - worker.held_runs, 0) })}
          </p>
        </CardHeader>
        <CardContent className="flex flex-col gap-3 text-sm">
          <WorkerRuns worker={worker} />
        </CardContent>
      </Card>
      <WorkerHeartbeat worker={worker} />
      <CheckoutList worker={worker} />
      {isOwner && view !== "revoked" ? <WorkerSharing worker={worker} /> : null}
      {isOwner ? <WorkerSettings worker={worker} /> : null}
    </div>
  );
}

function StatusNote({ worker, isOwner, admin }: { worker: Worker; isOwner: boolean; admin: boolean }) {
  const t = useTranslations("workers.detail");
  const format = useFormatter();
  const when = (value: string) => format.dateTime(new Date(value), { dateStyle: "medium", timeStyle: "short" });
  const view = workerView(worker);
  const notes: ReactNode[] = [];
  if (view === "revoked" && worker.revoked_at) {
    notes.push(
      <Note key="revoked" tone="muted" icon={Ban} testId="worker-revoked">
        {t("revoked", { time: when(worker.revoked_at) })}
      </Note>,
    );
  } else {
    if (worker.drained_at) {
      notes.push(
        <Note key="draining" tone="warning" icon={Pause} testId="worker-draining">
          {isOwner
            ? t("draining", { time: when(worker.drained_at) })
            : t("drainingNotOwner", { time: when(worker.drained_at), owner: worker.owner })}
        </Note>,
      );
    }
    if (view === "offline") {
      notes.push(
        <Note key="offline" tone="muted" icon={WifiOff} testId="worker-offline">
          {worker.last_heartbeat_at
            ? t("offline", { time: when(worker.last_heartbeat_at) })
            : t.rich("neverSeen", {
                hostname: worker.hostname,
                code: (chunks) => <code className="rounded bg-muted px-1 font-mono text-xs text-foreground">{chunks}</code>,
              })}
        </Note>,
      );
    }
    if (!worker.ready && view !== "offline") {
      notes.push(
        <Note key="not-ready" tone="warning" icon={ShieldOff} testId="worker-not-ready-note">
          {worker.ready_reason ? t("notReady", { reason: worker.ready_reason }) : t("notReadyNoReason")}
        </Note>,
      );
    }
    if (worker.quarantined_until) {
      notes.push(
        <Note key="quarantined" tone="warning" icon={ShieldOff} testId="worker-quarantined">
          {t("quarantined", { lost: worker.lost_runs ?? 0, time: when(worker.quarantined_until) })}
        </Note>,
      );
    }
    if (admin && !isOwner) {
      notes.push(
        <Note key="admin" tone="info" icon={ShieldAlert} testId="worker-as-admin">
          {t("asAdmin", { owner: worker.owner })}
        </Note>,
      );
    }
    notes.push(<UpdateNotes key="update" worker={worker} isOwner={isOwner} />);
  }
  return <div className="flex flex-col gap-2.5 empty:hidden">{notes}</div>;
}

function RuntimeIcon({ runtime }: { runtime: RuntimeInfo }) {
  if (runtime.available === true) return <CircleCheck className="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true" />;
  if (runtime.available === false) return <CircleMinus className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />;
  return <CircleHelp className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />;
}

function Runtimes({ worker, isOwner }: { worker: Worker; isOwner: boolean }) {
  const t = useTranslations("workers.detail.runtimes");
  const runtimes = readRuntimes(worker.runtimes);
  return (
    <SectionCard title={t("title")} testId="worker-runtimes">
      {runtimes.length === 0 ? (
        <p className="text-sm text-muted-foreground">{worker.last_heartbeat_at ? t("none") : t("empty")}</p>
      ) : (
        <ul className="flex flex-col divide-y">
          {runtimes.map((runtime) => (
            <li key={runtime.key} className="flex items-start gap-2.5 py-2 first:pt-0 last:pb-0" data-runtime={runtime.key}>
              <RuntimeIcon runtime={runtime} />
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="text-sm font-medium">{runtime.name}</span>
                {runtime.version || runtime.detail ? (
                  <span className="text-xs text-muted-foreground [overflow-wrap:anywhere]">
                    {[runtime.version ? t("version", { version: runtime.version }) : null, runtime.detail].filter(Boolean).join(", ")}
                  </span>
                ) : null}
              </div>
              <Badge variant={runtime.available === true ? "success" : runtime.available === false ? "outline" : "secondary"}>
                {runtime.available === true ? t("available") : runtime.available === false ? t("missing") : t("unknown")}
              </Badge>
            </li>
          ))}
        </ul>
      )}
      {worker.last_heartbeat_at ? <BrowserLine worker={worker} isOwner={isOwner} /> : null}
    </SectionCard>
  );
}

function Scope({ worker, isOwner, className }: { worker: Worker; isOwner: boolean; className?: string }) {
  const t = useTranslations("workers.detail.scope");
  const format = useFormatter();
  const webOnly = worker.dispatch_from === "web";
  const redNetworks = worker.red_networks ?? [];
  return (
    <SectionCard title={t("title")} testId="worker-scope" className={className}>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2.5 text-sm">
        {worker.pool ? (
          <>
            <dt className="text-muted-foreground">{t("pool")}</dt>
            <dd className="min-w-0" data-testid="worker-pool">
              <Link href={poolHref(worker.pool)} className={`${NAME_LINK} font-mono text-[13px]`}>
                {worker.pool}
              </Link>
            </dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">{t("projects")}</dt>
        <dd className="min-w-0">
          <ChipList items={worker.projects} empty="-" />
        </dd>
        <dt className="text-muted-foreground">{t("slots")}</dt>
        <dd className="tabular-nums">{t("slotsValue", { held: worker.held_runs, slots: worker.slots })}</dd>
        <dt className="text-muted-foreground">{t("labels")}</dt>
        <dd className="min-w-0"><ChipList items={worker.labels} empty={t("noLabels")} /></dd>
        <dt className="text-muted-foreground">{t("autoLabels")}</dt>
        <dd className="min-w-0" data-testid="worker-auto-labels"><ChipList items={worker.auto_labels} empty={t("noAutoLabels")} /></dd>
        {redNetworks.length > 0 ? (
          <>
            <dt className="text-muted-foreground">{t("redNetworks")}</dt>
            <dd className="min-w-0" data-testid="worker-red-networks">
              <ul className="flex flex-col gap-1">
                {redNetworks.map((network) => (
                  <li key={`${network.project}/${network.name}`} className="flex flex-wrap items-center gap-x-2 text-danger">
                    <span className="font-mono text-[13px]">{`${network.project}/${network.name}`}</span>
                    <span className="font-mono text-[13px]">{network.error ?? "-"}</span>
                    <time dateTime={network.probed_at} className="text-muted-foreground">
                      {format.dateTime(new Date(network.probed_at), { dateStyle: "medium", timeStyle: "short" })}
                    </time>
                  </li>
                ))}
              </ul>
            </dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">{t("taints")}</dt>
        <dd className="min-w-0" data-testid="worker-taints"><ChipList items={worker.taints} empty={t("noTaints")} /></dd>
        <dt className="text-muted-foreground">{t("plugins")}</dt>
        <dd className="min-w-0" data-testid="worker-plugins"><ChipList items={worker.plugins} empty={t("noPlugins")} /></dd>
        <dt className="text-muted-foreground">{t("permissions")}</dt>
        <dd className="flex items-start gap-1.5 text-attention">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span>{t("permissionsValue", { owner: worker.owner })}</span>
        </dd>
        <dt className="text-muted-foreground">{t("dispatch")}</dt>
        <dd data-testid="worker-dispatch" data-dispatch-from={worker.dispatch_from} data-shared={worker.shared}>
          {t(dispatchKey(worker.shared, webOnly), { owner: worker.owner })}
        </dd>
        <dt className="text-muted-foreground">{t("terminal")}</dt>
        <dd>{worker.allow_web_terminal ? t("terminalOn") : t("terminalOff")}</dd>
      </dl>
      {isOwner && workerView(worker) !== "revoked" ? <DispatchFromSwitch worker={worker} /> : null}
    </SectionCard>
  );
}

const ACTION_ICONS = { drain: Pause, undrain: Play, revoke: Power } as const;

/**
 * Drain, Resume and Revoke. Each waits for the hub, then says what happened in a toast; a failure the confirm dialog can
 * not help with (Resume has none, a 404 or 409 means the worker changed) closes it and stays as a toast until dismissed.
 */
function WorkerActions({ worker, isOwner }: { worker: Worker; isOwner: boolean }) {
  const t = useTranslations("workers.actions");
  const failure = useWorkerFailure();
  const write = useWorkerWrite((api, action: WorkerAction) => changeWorker(api, worker.id, action));
  const [confirming, setConfirming] = useState<"drain" | "revoke" | null>(null);
  const view = workerView(worker);
  if (view === "revoked") return null;
  const drained = worker.drained_at !== null;

  const run = async (action: WorkerAction) => {
    try {
      await write.mutateAsync(action); // resolves once the worker queries were reloaded
    } catch (error) {
      const failed = failure(error);
      if (action === "undrain" || failed.status === 404 || failed.status === 409) {
        setConfirming(null); // the page shows what the hub holds now; the reason stays in a toast
        notifyFailure(t(`${action}Failed`, { name: worker.name }), failed);
      }
      return; // anything else stays in the dialog
    }
    setConfirming(null);
    notify({ tone: "success", text: t(`${action}Success`, { name: worker.name }), description: t(`${action}SuccessText`) });
  };

  const open = (action: "drain" | "revoke") => {
    write.reset();
    setConfirming(action);
  };
  const error = write.isError && confirming ? failure(write.error) : null;
  const pendingUndrain = write.isPending && write.variables === "undrain";

  return (
    <>
      <div className="flex flex-wrap gap-2" data-testid="worker-actions">
        {drained ? (
          isOwner ? (
            <Button
              type="button"
              variant="outline"
              onClick={() => void run("undrain")}
              aria-disabled={write.isPending || undefined}
              busy={pendingUndrain}
              data-testid="worker-undrain"
            >
              <Play aria-hidden="true" />
              {pendingUndrain ? t("undrainPending") : t("undrain")}
            </Button>
          ) : null
        ) : (
          <Button type="button" variant="outline" onClick={() => open("drain")} data-testid="worker-drain">
            <Pause aria-hidden="true" />
            {t("drain")}
          </Button>
        )}
        <Button
          type="button"
          variant="outline"
          className="text-danger hover:text-danger"
          onClick={() => open("revoke")}
          data-testid="worker-revoke"
        >
          <Power aria-hidden="true" />
          {t("revoke")}
        </Button>
      </div>
      <ConfirmByName
        open={confirming !== null}
        onOpenChange={(next) => {
          if (!next) setConfirming(null);
        }}
        name={worker.name}
        icon={ACTION_ICONS[confirming ?? "drain"]}
        tone={confirming === "revoke" ? "danger" : "warning"}
        title={confirming === "revoke" ? t("revokeTitle", { name: worker.name }) : t("drainTitle", { name: worker.name })}
        description={
          confirming === "revoke" ? (
            <>
              <p>{t("revokeBody")}</p>
              {worker.held_runs > 0 ? <p className="font-medium text-foreground">{t("revokeHeld", { count: worker.held_runs })}</p> : null}
              <p>{t("audit")}</p>
            </>
          ) : (
            <>
              <p>{t("drainBody")}</p>
              {!isOwner ? <p className="font-medium text-foreground">{t("drainNotOwner", { owner: worker.owner })}</p> : null}
            </>
          )
        }
        confirmLabel={confirming === "revoke" ? t("revokeConfirm") : t("drainConfirm")}
        pendingLabel={confirming === "revoke" ? t("revokePending") : t("drainPending")}
        pending={write.isPending}
        error={error}
        onConfirm={() => void run(confirming ?? "drain")}
        testId={confirming === "revoke" ? "revoke-worker-dialog" : "drain-worker-dialog"}
      />
    </>
  );
}
