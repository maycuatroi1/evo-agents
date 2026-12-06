import { type ApiClient, call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { STACK_URL } from "./env";
import { type Account, bearerClient, machineToken, type Registration, registration } from "./hub";

export type Memory = components["schemas"]["Memory"];
export type MemoryType = "project" | "reference" | "user" | "feedback";

export type MemoryInput = {
  name: string;
  body: string;
  project?: string;
  location?: string;
  type?: MemoryType;
  level?: string;
  ifRevision?: number;
  agent?: string;
};

export function memoryProject(): Registration {
  return registration({
    sinks: [
      { id: "hub", kind: "hub", clearance: { level: "secret" } },
      { id: "claude-code@anthropic", kind: "agent-session", clearance: { level: "internal" } },
    ],
    repos: [
      { name: "api", origin: "https://github.com/example-org/api", default_branch: "main", path: "api" },
      { name: "web", origin: "https://github.com/example-org/web", default_branch: "main", path: "web" },
    ],
  });
}

export async function apiOf(account: Account): Promise<ApiClient> {
  return bearerClient(await machineToken(account));
}

export async function putMemory(api: ApiClient, input: MemoryInput): Promise<Memory> {
  const personal = input.project === undefined;
  return call(
    api.PUT("/v1/memories", {
      params: { query: { sink: "hub" } },
      body: {
        scope: personal ? "personal" : "project",
        project: input.project ?? null,
        location: input.location ?? (personal ? "notes-e2e" : "harness"),
        name: input.name,
        type: input.type ?? "project",
        body: input.body,
        label: personal ? null : { level: input.level ?? "internal", integrity: "U" },
        if_revision: input.ifRevision ?? null,
        ...(input.agent ? { agent: input.agent } : {}),
      },
    }),
  );
}

export function memoryFile(title: string, description: string, text: string, type: MemoryType = "project"): string {
  return `---\nname: ${title}\ndescription: ${description}\nmetadata:\n  type: ${type}\n---\n${text}\n`;
}

export async function markAgentMemory(memoryId: number, state: { archived?: boolean; stale?: boolean; read?: boolean }): Promise<void> {
  const response = await fetch(`${STACK_URL}/memories/state`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ memory_id: memoryId, ...state }),
  });
  if (!response.ok) throw new Error(`hub_stack /memories/state: ${response.status} ${await response.text()}`);
}
