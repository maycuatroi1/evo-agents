"use client";

import { useQuery } from "@tanstack/react-query";
import { Info } from "lucide-react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Skeleton } from "@/components/ui/skeleton";
import { agentsQuery } from "@/lib/agent-queries";
import { type Agent, usableAgents } from "@/lib/agents";
import { browserApi } from "@/lib/api/browser";

import type { AgentChoice } from "./agent-picker";

export function useAgentChoice(project: string): AgentChoice {
  const state = useQuery(agentsQuery(browserApi, project));
  const agents = usableAgents(state.data ?? []);
  const [handle, choose] = useState<string | null>(null);
  const agent = agents.find((candidate) => candidate.handle === handle) ?? agents.find((candidate) => candidate.is_default) ?? null;
  return { agents, agent, choose, loading: state.isPending, failed: state.isError };
}

export const AgentField = dynamic(() => import("./agent-picker").then((module) => module.AgentField), {
  ssr: false,
  loading: () => <Skeleton className="h-[62px] w-full" data-testid="dispatch-agent-loading" />,
});

export function AgentBlocked({ agent }: { agent: Agent }) {
  const t = useTranslations("runs.agent");
  return (
    <p className="flex min-w-0 flex-1 items-start gap-2 text-sm text-pretty text-danger" role="status" aria-live="polite" data-testid="dispatch-agent-blocked">
      <Info className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span>{t("blocked", { handle: agent.handle })}</span>
    </p>
  );
}
