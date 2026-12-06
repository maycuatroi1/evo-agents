"use client";

import { LazyAgentAccountsCard } from "@/components/accounts/agent-accounts-lazy";
import { LazyAgentWorkersPanel } from "@/components/agents/agent-workers-lazy";
import type { AgentPanels } from "@/components/chats/agent-sheet";

export const AGENT_PANELS: AgentPanels = {
  workers: (agent) => <LazyAgentWorkersPanel key={`${agent.project}/${agent.handle}`} project={agent.project} handle={agent.handle} />,
  accounts: (agent) => <LazyAgentAccountsCard key={`${agent.project}/${agent.handle}`} project={agent.project} handle={agent.handle} />,
};
