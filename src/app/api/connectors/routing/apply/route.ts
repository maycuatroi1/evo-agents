import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { connectorRoutes } from "@/db/schema";
import { spaceBySlug } from "@/lib/create/spaces";
import { crewOfSpace } from "@/lib/crew/campaign";
import { syncCrew } from "@/lib/crew/profiles";
import { languageVerdict, languageSpent } from "@/lib/connectors/language";
import { hubModels } from "@/lib/connectors/hub-models";
import { failure, hubAs } from "@/lib/connectors/http-api";
import { guardAdmin } from "@/lib/connectors/overview";
import { applyCrewModels, crewModels, routesWith } from "@/lib/connectors/routing";
import { pgConnectorStore, routeOf } from "@/lib/connectors/store";

const Body = z.object({ space: z.string().min(1).max(80) });

// Write the Routing table's language models into the space's crew profiles on the hub: each agent's model
// allowlist gets its primary then its fallback, or the fallback first when the primary may not run now (not
// approved, its cap spent). The hub's runtime runs the first of the list.
export async function POST(req: Request) {
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const space = await spaceBySlug(d, parsed.data.space);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  if (!space.hubProject) return NextResponse.json({ error: "this space has no hub project" }, { status: 409 });
  const hub = hubAs(guard.session.token);
  try {
    const [models, rows, { crew }] = await Promise.all([hubModels(hub, space.hubProject), d.select().from(connectorRoutes), crewOfSpace(d, space.id)]);
    const routes = routesWith(rows.map((r) => routeOf(r, r.slot)));
    const store = pgConnectorStore(d);
    const verdicts = await languageVerdict(store, models, routes, space.id, (role) => languageSpent(d, role));
    const picked = crewModels(routes, verdicts);
    const synced = await syncCrew(hub, space.hubProject, applyCrewModels(crew, picked));
    return NextResponse.json({ synced, picked });
  } catch (e) {
    return failure(e);
  }
}
