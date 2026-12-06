"use client";

import dynamic from "next/dynamic";

import { TableSkeleton } from "@/components/states/states";

export const LazyAgentAccountsCard = dynamic(() => import("./agent-accounts-card").then((module) => module.AgentAccountsCard), {
  ssr: false,
  loading: () => <TableSkeleton rows={2} />,
});

export const LazyAgentAccountsGroup = dynamic(() => import("./agent-accounts-group").then((module) => module.AgentAccountsGroup), {
  ssr: false,
  loading: () => <TableSkeleton rows={2} />,
});
