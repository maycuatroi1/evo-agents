import { ADAPTER_CONNECTORS, type AdapterConnector } from "../connectors/registry";

// The composer's list of media connectors, read from the connector registry (src/lib/connectors/registry.ts).
// Browser-safe data. Text goes to the hub's agents: the language models are the hub gateway's, routed per agent on
// the Connectors screen, so no text connector is listed here.

export type Capability = "text" | "image" | "video" | "voice" | "music";

const OUTPUT: Record<AdapterConnector["models"][number]["output"], Capability> = { image: "image", video: "video", audio: "voice" };

export interface CatalogConnector {
  id: string;
  label: string;
  capability: Capability;
  /** The model a call without one uses: the connector's first. */
  model: string;
}

export const CONNECTORS: readonly CatalogConnector[] = ADAPTER_CONNECTORS.map((c) => ({
  id: c.id,
  label: c.name,
  capability: c.capability === "music" ? "music" : OUTPUT[c.models[0]!.output],
  model: c.models[0]!.id,
}));

export type ConnectorId = string;
export const CONNECTOR_IDS = CONNECTORS.map((c) => c.id) as [ConnectorId, ...ConnectorId[]];
