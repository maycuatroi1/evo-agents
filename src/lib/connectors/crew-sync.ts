import { and, eq, isNotNull } from "drizzle-orm";
import type { Db } from "@/db/client";
import { connectorRoutes, spaces } from "@/db/schema";
import { crewOfSpace } from "../crew/campaign";
import { syncCrew, type SyncAction } from "../crew/profiles";
import type { CrewRole } from "../crew/roles";
import type { HubCall } from "../dlp";
import { hubModels } from "./hub-models";
import { languageSpent, languageVerdict } from "./language";
import { applyCrewModels, crewModels, routesWith, type CrewBlocked, type CrewPick } from "./routing";
import { pgConnectorStore, routeOf } from "./store";
import type { ConnectorStore } from "./service";

// The Routing table's language models written into a brand space's crew profiles on the hub. The Apply button runs it
// for one space; a governance change (an approval given or taken back, a connector switched, a space toggled, a route
// saved) runs it again for every space it touches, so a revoked model leaves the crew's allowlists at once.

export interface CrewApplied {
  synced: { handle: string; action: SyncAction }[];
  picked: Record<CrewRole, CrewPick>;
  /** The roles left with no model to run: the hub refuses their runs until a model is approved or routed. */
  blocked: CrewBlocked[];
}

export async function applyRoutingToSpace(d: Db, hub: HubCall, space: { id: string; hubProject: string }, store: ConnectorStore = pgConnectorStore(d)): Promise<CrewApplied> {
  const [models, rows, { crew }] = await Promise.all([hubModels(hub, space.hubProject), d.select().from(connectorRoutes), crewOfSpace(d, space.id)]);
  const routes = routesWith(rows.map((r) => routeOf(r, r.slot)));
  const verdicts = await languageVerdict(store, models, routes, space.id, (role) => languageSpent(d, role));
  const picked = crewModels(routes, verdicts);
  const applied = applyCrewModels(crew, picked, (model) => models.accounts?.[model] ?? []);
  // Apply owns the credential axis: each agent leases the accounts of the models it may run, and no other.
  const synced = await syncCrew(hub, space.hubProject, applied.crew, { credential: "set" });
  return { synced, picked, blocked: applied.blocked };
}

export interface CrewReapplied {
  spaces: number;
  /** handle: why, for every role left with no model. */
  blocked: string[];
  /** The spaces whose hub profiles could not be written now: Apply them again by hand. */
  failed: string[];
}

/** Apply the Routing table again to every brand space with a hub project, or to the one given. */
export async function reapplyCrewModels(d: Db, hub: HubCall, only?: string): Promise<CrewReapplied> {
  const rows = await d
    .select({ id: spaces.id, slug: spaces.slug, hubProject: spaces.hubProject })
    .from(spaces)
    .where(only ? and(isNotNull(spaces.hubProject), eq(spaces.id, only)) : isNotNull(spaces.hubProject));
  const out: CrewReapplied = { spaces: 0, blocked: [], failed: [] };
  const store = pgConnectorStore(d);
  for (const s of rows) {
    try {
      const r = await applyRoutingToSpace(d, hub, { id: s.id, hubProject: s.hubProject! }, store);
      out.spaces += 1;
      out.blocked.push(...r.blocked.map((b) => `${b.handle}: ${b.message}`));
    } catch {
      // The hub said no or is down: the change is saved, the screen says which spaces still need Apply.
      out.failed.push(s.slug);
    }
  }
  return out;
}
