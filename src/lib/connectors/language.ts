import { sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { ROLE_DEFAULTS } from "../crew/roles";
import { gate, type GateResult } from "./governance";
import type { HubModels } from "./hub-models";
import { connectorById, slotById, type Route, type RouteTarget } from "./registry";
import type { ConnectorStore } from "./service";
import { monthStart } from "./store";

// The gate for a language model: the same switch, brand-space toggle and approvals as an adapter, a provider account
// on the hub in place of a key, and the agent's cap against what its runs cost this month: the sum of the
// `evo.usage` events the threads kept from the hub's run events, in every space the agent runs in.

/** USD the crew role's hub runs cost this month. */
export async function languageSpent(db: Db, role: string): Promise<number> {
  // A crew agent's handle is `<space>-<role slug>` (crew/profiles.ts).
  const slug = (ROLE_DEFAULTS as Record<string, { slug: string } | undefined>)[role]?.slug ?? role;
  const rows = await db.execute(sql`
    select coalesce(sum((event #>> '{value,costUsd}')::float8), 0)::float8 as usd
    from thread_events
    where type = 'CUSTOM' and event ->> 'name' = 'evo.usage' and event #>> '{value,agent}' like ${`%-${slug}`} and created_at >= ${monthStart}`);
  return Number((rows.rows[0] as { usd?: number } | undefined)?.usd ?? 0);
}

/** May the target run for the route's agent now. */
export type LanguageVerdict = (t: RouteTarget, route: Route) => GateResult;

/** The verdicts of the Routing table's language targets, read once, for `crewModels`. */
export async function languageVerdict(
  store: ConnectorStore,
  hub: HubModels,
  routes: Route[],
  spaceId: string,
  spent: (role: string) => Promise<number>,
): Promise<LanguageVerdict> {
  const out = new Map<string, GateResult>();
  const keyOf = (t: RouteTarget, route: Route) => `${route.slot}|${t.connector}|${t.model}`;
  for (const route of routes) {
    const slot = slotById(route.slot);
    if (slot?.capability !== "language") continue;
    for (const t of [route.primary, route.fallback]) {
      if (!t) continue;
      const c = connectorById(t.connector);
      if (!c || c.route !== "hub") {
        out.set(keyOf(t, route), { ok: false, reason: "no_route", message: `${t.connector} is not a language connector` });
        continue;
      }
      const runnable = hub.languages.find((l) => l.connector === c.id)?.models.includes(t.model) ?? false;
      if (!runnable) {
        out.set(keyOf(t, route), { ok: false, reason: "no_route", message: `no provider account on the hub runs ${t.model}` });
        continue;
      }
      const [governance, spaceEnabled, agentSpentUsd] = await Promise.all([store.governance(c.id), store.spaceEnabled(c.id, spaceId), spent(slot.agent)]);
      out.set(
        keyOf(t, route),
        gate({
          connector: c,
          governance,
          // The hub holds the key: a runnable model is a live one, so it needs its approvals.
          hasKey: true,
          spaceEnabled,
          level: route.maxLevel,
          maxLevel: route.maxLevel,
          // The connector's own cap counts the crew's runs as the agent's; the hub meters the rest.
          connectorSpentUsd: agentSpentUsd,
          agentSpentUsd,
          agentCapUsd: route.monthlyCapUsd,
          // Any further run passes a cap already reached.
          estimateUsd: 1e-6,
        }),
      );
    }
  }
  return (t, route) => out.get(keyOf(t, route)) ?? { ok: false, reason: "no_route", message: "not routed" };
}
