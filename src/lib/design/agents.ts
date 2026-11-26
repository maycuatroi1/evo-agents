// The six agents of a crew. Each is told apart by shape, colour and name together, never by colour alone.

export const AGENT_SHAPES = ["circle", "square", "shield", "diamond", "star", "triangle"] as const;
export type AgentShape = (typeof AGENT_SHAPES)[number];

export interface Agent {
  id: "lead" | "brand" | "compliance" | "copy" | "visual" | "producer";
  /** The name shown everywhere; agent names are product terms and stay the same in every locale. */
  name: string;
  /** The handle used in the composer: @Lead, @Copywriter. */
  handle: string;
  shape: AgentShape;
  /** The colour token of the agent, a graphic token of src/lib/design/tokens.ts. */
  color: "a-lead" | "a-brand" | "a-comp" | "a-copy" | "a-visual" | "a-prod";
}

export const AGENTS = [
  { id: "lead", name: "Lead", handle: "Lead", shape: "circle", color: "a-lead" },
  { id: "brand", name: "Brand Guardian", handle: "BrandGuardian", shape: "square", color: "a-brand" },
  { id: "compliance", name: "Compliance", handle: "Compliance", shape: "shield", color: "a-comp" },
  { id: "copy", name: "Copywriter", handle: "Copywriter", shape: "diamond", color: "a-copy" },
  { id: "visual", name: "Visual", handle: "Visual", shape: "star", color: "a-visual" },
  { id: "producer", name: "Producer", handle: "Producer", shape: "triangle", color: "a-prod" },
] as const satisfies readonly Agent[];

export type AgentId = Agent["id"];

export function agentById(id: AgentId): Agent {
  return AGENTS.find((a) => a.id === id)!;
}
