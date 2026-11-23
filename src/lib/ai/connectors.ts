import { createHash } from "node:crypto";
import { CONNECTORS, type Capability, type ConnectorId } from "./catalog";

// A connector is live when the environment names the adapter gateway (AI_GATEWAY_URL) and the connector's key
// (AI_KEY_<ID>); otherwise it runs in sandbox mode: a deterministic stand-in that calls nothing, so the whole flow
// runs on a dev or demo machine. Server only: the browser reads the catalog.

export { CONNECTORS, CONNECTOR_IDS, type Capability, type ConnectorId } from "./catalog";

export interface Generation {
  connector: ConnectorId;
  capability: Capability;
  mode: "sandbox" | "live";
  text: string;
  url: string | null;
}

export interface Connector {
  id: ConnectorId;
  label: string;
  capability: Capability;
  mode: "sandbox" | "live";
  generate(prompt: string): Promise<Generation>;
}

const EXT: Record<Capability, string> = { text: "txt", image: "png", video: "mp4", voice: "mp3" };

export const keyEnv = (id: ConnectorId) => `AI_KEY_${id.toUpperCase()}`;

function sandbox(c: (typeof CONNECTORS)[number]): Connector {
  return {
    ...c,
    mode: "sandbox",
    async generate(prompt) {
      const seed = createHash("sha256").update(`${c.id}\n${prompt}`).digest("hex").slice(0, 12);
      const first = prompt.trim().split(/\s+/).slice(0, 12).join(" ");
      const text =
        c.capability === "text"
          ? `[sandbox ${c.label} ${seed}] Three options for: ${first}\n1. Option A\n2. Option B\n3. Option C`
          : `[sandbox ${c.label} ${seed}] ${c.capability} for: ${first}`;
      const url = c.capability === "text" ? null : `sandbox://${c.id}/${seed}.${EXT[c.capability]}`;
      return { connector: c.id, capability: c.capability, mode: "sandbox", text, url };
    },
  };
}

function live(c: (typeof CONNECTORS)[number], gateway: string, key: string, fetchImpl: typeof fetch): Connector {
  return {
    ...c,
    mode: "live",
    async generate(prompt) {
      const res = await fetchImpl(`${gateway.replace(/\/+$/, "")}/v1/generate`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
        body: JSON.stringify({ provider: c.id, capability: c.capability, prompt }),
        redirect: "manual",
      });
      if (!res.ok) throw new Error(`${c.label} answered ${res.status}`);
      const out = (await res.json()) as { text?: unknown; url?: unknown };
      return {
        connector: c.id,
        capability: c.capability,
        mode: "live",
        text: typeof out.text === "string" ? out.text : "",
        url: typeof out.url === "string" && /^https:\/\//.test(out.url) ? out.url : null,
      };
    },
  };
}

/** The connector `id` as this environment runs it, or null for an unknown id. */
export function connector(
  id: string,
  env: Record<string, string | undefined> = process.env,
  fetchImpl: typeof fetch = fetch,
): Connector | null {
  const c = CONNECTORS.find((x) => x.id === id);
  if (!c) return null;
  const gateway = env.AI_GATEWAY_URL;
  const key = env[keyEnv(c.id)];
  return gateway && key ? live(c, gateway, key, fetchImpl) : sandbox(c);
}
