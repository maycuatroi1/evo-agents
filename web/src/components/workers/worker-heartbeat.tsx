"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useTranslations } from "next-intl";

import { NAME_LINK } from "@/components/data/identifier";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { browserApi } from "@/lib/api/browser";

import { Ago } from "./ago";
import { HeartbeatStrip } from "./heartbeat-strip";
import { machineHref, machineQuery, type Worker } from "./queries";

/** The machine's key of a worker: what its daemon sends as `machine`, else its hostname (docs/workers.md, Machines). */
function machineKey(worker: Pick<Worker, "machine" | "hostname">): string {
  return worker.machine ?? worker.hostname;
}

/**
 * The worker's heartbeat over the last 24 hours, from the minutes the hub recorded for it on its machine
 * (GET /v1/machines/{key}?worker=), with a link to the machine's page. A revoked worker has no machine to read.
 */
export function WorkerHeartbeat({ worker }: { worker: Worker }) {
  const t = useTranslations("workers.detail");
  const key = machineKey(worker);
  const revoked = worker.status === "revoked";
  const { data, isError } = useQuery({ ...machineQuery(browserApi, key, "1h", worker.id), enabled: !revoked });
  return (
    <Card data-testid="worker-heartbeat">
      <CardHeader className="sm:grid-cols-[1fr_auto]">
        <CardTitle>
          <h2>{t("heartbeat.title")}</h2>
        </CardTitle>
        <p className="text-sm text-muted-foreground sm:col-start-2 sm:row-start-1 sm:self-center" data-testid="worker-last-heartbeat">
          {worker.last_heartbeat_at ? (
            <>
              {t("heartbeat.last")} <Ago value={worker.last_heartbeat_at} never="" />
            </>
          ) : (
            t("heartbeat.never")
          )}
        </p>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {revoked ? (
          <p className="text-sm text-muted-foreground">{t("heartbeat.revoked")}</p>
        ) : data ? (
          <HeartbeatStrip heartbeat={data.heartbeat} />
        ) : isError ? (
          <p className="text-sm text-muted-foreground">{t("heartbeat.unavailable")}</p>
        ) : (
          <div className="flex flex-col gap-2" aria-hidden="true">
            <Skeleton className="h-7 w-full" />
            <Skeleton className="h-4 w-48" />
          </div>
        )}
        {revoked ? null : (
          <p className="text-sm">
            <Link href={machineHref(key)} className={NAME_LINK} data-testid="worker-machine-link">
              {t("heartbeat.machine", { name: data?.hostname ?? worker.hostname })}
            </Link>
          </p>
        )}
      </CardContent>
    </Card>
  );
}

