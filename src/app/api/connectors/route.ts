import { NextResponse } from "next/server";
import { isNotNull } from "drizzle-orm";
import { db } from "@/db/client";
import { spaces } from "@/db/schema";
import { spaceBySlug } from "@/lib/create/spaces";
import { hubModels, type HubModels } from "@/lib/connectors/hub-models";
import { hubAs } from "@/lib/connectors/http-api";
import { guardAdmin, overview } from "@/lib/connectors/overview";

// The Connectors screen's data. `?space=` picks the brand space whose hub project lists the runnable language
// models; without it, the first space that has a hub project.
export async function GET(req: Request) {
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const d = db();
  const slug = new URL(req.url).searchParams.get("space");
  const project = slug
    ? ((await spaceBySlug(d, slug))?.hubProject ?? null)
    : ((await d.select({ p: spaces.hubProject }).from(spaces).where(isNotNull(spaces.hubProject)).limit(1))[0]?.p ?? null);
  let hub: HubModels | null = null;
  try {
    hub = await hubModels(hubAs(guard.session.token), project);
  } catch {
    // The hub is down or refuses: language connectors show as needing an account, adapters are unaffected.
    hub = null;
  }
  return NextResponse.json(await overview(d, hub), { headers: { "Cache-Control": "no-store" } });
}
