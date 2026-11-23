// The external generative AI connectors, one per tool, grouped by what they make. Browser-safe data: the
// server-only adapters are in connectors.ts.

export type Capability = "text" | "image" | "video" | "voice";

export const CONNECTORS = [
  { id: "chatgpt", label: "ChatGPT", capability: "text" },
  { id: "claude", label: "Claude", capability: "text" },
  { id: "perplexity", label: "Perplexity", capability: "text" },
  { id: "midjourney", label: "Midjourney", capability: "image" },
  { id: "firefly", label: "Firefly", capability: "image" },
  { id: "kling", label: "Kling", capability: "video" },
  { id: "runway", label: "Runway", capability: "video" },
  { id: "elevenlabs", label: "ElevenLabs", capability: "voice" },
] as const satisfies readonly { id: string; label: string; capability: Capability }[];

export type ConnectorId = (typeof CONNECTORS)[number]["id"];
export const CONNECTOR_IDS = CONNECTORS.map((c) => c.id) as [ConnectorId, ...ConnectorId[]];
