"use client";

import { Boxes, Plus } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { notify } from "@/components/feedback/toast";
import { PageHeader } from "@/components/shell/page-header";
import { QueryView, useHubQuery } from "@/components/states/query-view";
import { ListSkeleton } from "@/components/states/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { browserApi } from "@/lib/api/browser";
import type { ApiErrorInfo } from "@/lib/api/errors";

import { useRecordPrefetched } from "./hooks";
import { MachinesView, usePageView } from "./machines-view";
import { summarize } from "./model";
import { machinesQuery, POOLS_HREF, type Worker, workerKeys, workersQuery } from "./queries";
import { RegisterDialog } from "./register-dialog";
import { Summary, WorkerList } from "./workers-list";

/**
 * The workers the visitor owns (every worker for a hub admin), refreshed every 10 seconds: by default grouped by the
 * machines they run on (GET /v1/machines), or one row per worker with `?view=workers`.
 */
export function WorkersPage({ initialError }: { initialError: ApiErrorInfo | null }) {
  const t = useTranslations("workers");
  // The page's main query: the top bar says from it whether the page is current (every 10 seconds).
  const state = useHubQuery(workersQuery(browserApi), initialError, { live: true });
  const machines = useHubQuery(machinesQuery(browserApi), initialError);
  const [view] = usePageView();
  const [registering, setRegistering] = useState(false);
  useRecordPrefetched(workerKeys.list, (data) => data as Worker[]);
  const live = state.status === "success" ? state.data.filter((worker) => worker.status !== "revoked").length : null;
  const machineCount = machines.status === "success" ? machines.data.machines.length : null;

  return (
    <>
      <PageHeader
        title={t("title")}
        tags={
          live !== null ? (
            <Badge variant="secondary" data-testid="workers-count">
              {machineCount !== null ? t("machines.countTag", { workers: live, machines: machineCount }) : t("count", { count: live })}
            </Badge>
          ) : null
        }
        actions={
          <>
            <Button variant="outline" asChild data-testid="workers-pools">
              <Link href={POOLS_HREF}>
                <Boxes aria-hidden="true" />
                {t("poolsButton")}
              </Link>
            </Button>
            <Button onClick={() => setRegistering(true)} data-testid="workers-register">
              <Plus aria-hidden="true" />
              {t("registerButton")}
            </Button>
          </>
        }
      />
      <QueryView state={state} loading={<ListSkeleton metrics={4} />}>
        {(workers) =>
          // No live worker: the Workers list's empty state (Register, Show revoked), not a Machines view with nothing in it.
          view === "workers" || live === 0 ? (
            <div className="flex flex-col gap-6">
              {workers.length > 0 ? <Summary summary={summarize(workers)} /> : null}
              <WorkerList workers={workers} onRegister={() => setRegistering(true)} />
            </div>
          ) : (
            <QueryView state={machines} loading={<ListSkeleton metrics={4} />}>
              {(data) => <MachinesView data={data} workers={workers} />}
            </QueryView>
          )
        }
      </QueryView>
      <RegisterDialog open={registering} onOpenChange={setRegistering} onJoined={notify} />
    </>
  );
}
