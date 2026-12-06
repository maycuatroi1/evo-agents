"use client";

import dynamic from "next/dynamic";
import { useMemo } from "react";

import { type PeekProps, PlansList } from "@/components/plans/plans-list";
import { useCanDispatch } from "@/components/runs/hooks";
import type { ApiErrorInfo } from "@/lib/api/errors";

const PlanPeek = dynamic(() => import("./plan-peek").then((module) => module.PlanPeek), { ssr: false });

function Peek(props: PeekProps) {
  return <PlanPeek {...props} />;
}

export function PlansRoute({ project, initialError }: { project: string; initialError: ApiErrorInfo | null }) {
  const canWrite = useCanDispatch(project);
  const slots = useMemo(() => ({ Peek, canWrite }), [canWrite]);
  return <PlansList project={project} initialError={initialError} slots={slots} />;
}
