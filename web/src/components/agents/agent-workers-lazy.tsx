"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";

export const LazyAgentWorkersPanel = dynamic(() => import("./agent-workers-panel").then((module) => module.AgentWorkersPanel), {
  ssr: false,
  loading: () => <Skeleton className="h-56 w-full rounded-md" />,
});
