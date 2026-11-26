import { adapterConnector } from "../connectors/registry";
import { sandboxResult } from "../connectors/sandbox";
import { CONNECTORS, type Capability, type ConnectorId } from "./catalog";

// The earlier connector interface, kept for callers written against it: `connector(id).generate(prompt)` answers
// the deterministic sandbox output of the registry's connector and calls nothing. A call that may go out (a key,
// approvals, the space's switch, caps, DLP, fallback, long jobs) goes through `governedCall` in
// src/lib/connectors/service.ts, or `POST /api/spaces/{slug}/generate` from the browser. Server only.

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

/** The registry's connector `id` in sandbox mode, or null for an id the registry does not have. The environment and
 * fetch arguments of the earlier interface are accepted and unused: no key is read from the environment any more. */
export function connector(id: string, env?: Record<string, string | undefined>, fetchImpl?: typeof fetch): Connector | null {
  void env;
  void fetchImpl;
  const c = CONNECTORS.find((x) => x.id === id);
  const registered = adapterConnector(id);
  if (!c || !registered) return null;
  return {
    ...c,
    mode: "sandbox",
    async generate(prompt) {
      const out = sandboxResult(registered, c.model, prompt);
      return { connector: c.id, capability: c.capability, mode: "sandbox", text: out.text, url: out.url };
    },
  };
}
