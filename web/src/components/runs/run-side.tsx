"use client";

import dynamic from "next/dynamic";
import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

import type { Run, RunEvent } from "./queries";
import { RunAccess } from "./run-access";
import { RunAccounts } from "./run-accounts";
import { RunAutonomy } from "./run-autonomy";
import { RunCredentials } from "./run-credentials";
import { RunDetails, RunResult } from "./run-facts";
import type { RunViewer } from "./run-model";
import { RunPlanSteps } from "./run-plan-steps";
import { RunRouting } from "./run-routing";
import { RunSessions } from "./run-sessions";
import { RunSpend } from "./run-spend";
import { UsageMeter } from "./usage-meter";

const RunCrew = dynamic(() => import("./run-crew").then((module) => module.RunCrew), { ssr: false });

const FLAT_SECTIONS =
  "gap-0 [&>section]:rounded-none [&>section]:border-0 [&>section]:bg-transparent [&>section]:shadow-none [&>section>div]:border-0 [&>section>div]:px-0 [&>section>div:first-child]:pt-0 [&>section>div:first-child]:pb-1 [&>section+section]:border-t [&>section+section]:pt-5 [&>section]:pb-5 [&_[data-steps]]:-mx-2";

export function RunSide({
  run,
  viewer,
  owner,
  events,
  flat,
  details = null,
}: {
  run: Run;
  viewer: RunViewer | null;
  owner: boolean;
  events: RunEvent[];
  flat: boolean;
  details?: ReactNode;
}) {
  const plan = run.kind === "plan";
  if (details) {
    return (
      <div className={cn("relative grid min-w-0 items-start gap-4 md:grid-cols-2 xl:grid-cols-1", flat && FLAT_SECTIONS)} data-testid="run-side">
        {details}
        <RunSpend run={run} />
      </div>
    );
  }
  return (
    <div className={cn("relative grid min-w-0 items-start gap-4 md:grid-cols-2 xl:grid-cols-1", flat && FLAT_SECTIONS)} data-testid="run-side">
      {plan ? <RunPlanSteps run={run} /> : null}
      {run.autonomy ? <RunAutonomy run={run} /> : null}
      {run.routing ? <RunRouting run={run} /> : null}
      <RunDetails
        run={run}
        viewer={viewer}
        more={
          owner ? (
            <>
              <RunAccounts run={run} />
              <RunCredentials run={run} />
            </>
          ) : null
        }
      />
      <UsageMeter run={run} events={events} />
      <RunSpend run={run} />
      <RunCrew run={run} />
      <RunAccess run={run} owner={owner} />
      {plan && run.session_per_step ? <RunSessions run={run} /> : null}
      <RunResult run={run} />
    </div>
  );
}
