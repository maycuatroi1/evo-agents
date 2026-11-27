import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { HUB_CONNECTORS, type HubConnector } from "./registry";

// The language side of the registry, read from the hub: the model catalog's providers and their aliases
// (GET /v1/model-catalog), the models the signed-in person may run in the space's project through the provider
// accounts the hub holds (GET /v1/projects/{p}/runnable-models), and whether the hub's model gateway is up
// (GET /v1/health). No key is ever read: the hub keeps them.

export interface CatalogProvider {
  id: string;
  alias: string;
  name: string;
  group?: string;
  default_model?: string | null;
}

export interface RunnableModel {
  model: string;
  prefix: string;
  runtimes: string[];
  accounts: string[];
}

export interface HubLanguage {
  connector: string;
  /** The models a run may ask for now, `<prefix>/<model>`. */
  models: string[];
  /** Provider accounts that serve them. */
  accounts: number;
  /** The catalog lists the provider at the hub's gateway version. */
  inCatalog: boolean;
}

export interface HubModels {
  gateway: "ok" | "error" | "off" | "unknown";
  languages: HubLanguage[];
  /** `<prefix>/<model>`: the names of the provider accounts that serve it. A crew profile's credential axis must allow
   * them, or the hub's runtime finds no account its agent may use. */
  accounts?: Record<string, string[]>;
}

async function getJson<T>(hub: HubCall, path: string): Promise<T> {
  const res = await hub(path, { method: "GET" });
  if (!res.ok) throw new HubError(res.status, `the hub refused ${path.split("?")[0]} (${res.status})`);
  return (await res.json()) as T;
}

/** Which language connector a runnable model belongs to, by the alias of its provider in the catalog. */
export function languageOf(prefix: string, catalog: CatalogProvider[]): HubConnector | undefined {
  const provider = catalog.find((p) => p.alias === prefix || p.id === prefix);
  return provider ? HUB_CONNECTORS.find((c) => c.hubProviders.includes(provider.id)) : undefined;
}

export function groupLanguages(catalog: CatalogProvider[], runnable: RunnableModel[]): HubLanguage[] {
  return HUB_CONNECTORS.map((c) => {
    const mine = runnable.filter((m) => languageOf(m.prefix, catalog)?.id === c.id);
    return {
      connector: c.id,
      models: mine.map((m) => m.model),
      accounts: new Set(mine.flatMap((m) => m.accounts)).size,
      inCatalog: catalog.some((p) => c.hubProviders.includes(p.id)),
    };
  });
}

export async function hubModels(hub: HubCall, project: string | null): Promise<HubModels> {
  const [catalog, runnable, health] = await Promise.all([
    getJson<{ providers: CatalogProvider[] }>(hub, "/v1/model-catalog").then((b) => b.providers ?? []),
    project ? getJson<RunnableModel[]>(hub, `/v1/projects/${encodeURIComponent(project)}/runnable-models`) : Promise.resolve([] as RunnableModel[]),
    getJson<{ gateway?: string }>(hub, "/v1/health").catch(() => ({ gateway: "unknown" })),
  ]);
  const g = health.gateway;
  return {
    gateway: g === "ok" || g === "error" || g === "off" ? g : "unknown",
    languages: groupLanguages(catalog, runnable),
    accounts: Object.fromEntries(runnable.map((m) => [m.model, m.accounts])),
  };
}
