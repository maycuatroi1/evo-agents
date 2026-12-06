import type { ComponentType } from "react";

import type { Agent } from "@/lib/agents";
import type { ChatHomeAgent } from "@/lib/chat-keys";

export type AgentPanelProps = { project: string; agent: Agent; canChange: boolean; onSaved: (agent: Agent) => void };
export type NewAgentProps = { project: string; open: boolean; onOpenChange: (open: boolean) => void; onSaved: (agent: Agent) => void };
export type TestChatProps = { agent: ChatHomeAgent };

export type DesignerSlots = {
  AgentPanel: ComponentType<AgentPanelProps>;
  NewAgent: ComponentType<NewAgentProps>;
  TestChat: ComponentType<TestChatProps>;
};
