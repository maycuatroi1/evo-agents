import { NextResponse } from "next/server";
import { sql } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { connectorRoutes } from "@/db/schema";
import { guardAdmin } from "@/lib/connectors/overview";
import { reapplyCrewModels } from "@/lib/connectors/crew-sync";
import { hubAs } from "@/lib/connectors/http-api";
import { DATA_LEVELS, slotById, type Route } from "@/lib/connectors/registry";
import { routeProblem } from "@/lib/connectors/routing";

const Target = z.object({ connector: z.string().min(1).max(40), model: z.string().min(1).max(160) }).nullable();
const Body = z.object({
  routes: z
    .array(z.object({ slot: z.string().min(1).max(60), primary: Target, fallback: Target, maxLevel: z.enum(DATA_LEVELS), monthlyCapUsd: z.number().min(0).max(1_000_000).nullable() }))
    .min(1)
    .max(40),
});

// Save rows of the Routing table. Each row is checked: its models must make what the task needs, and its fallback
// must differ from its primary. A saved language route is written into every brand space's crew profiles at once.
export async function PUT(req: Request) {
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const routes = parsed.data.routes as Route[];
  for (const r of routes) {
    const problem = routeProblem(r);
    if (problem) return NextResponse.json({ error: `${r.slot}: ${problem}` }, { status: 400 });
  }
  const d = db();
  await d.transaction(async (tx) => {
    for (const r of routes) {
      const row = { primary: r.primary, fallback: r.fallback, maxLevel: r.maxLevel, monthlyCapUsd: r.monthlyCapUsd, updatedBy: guard.session.login, updatedAt: sql`now()` };
      await tx.insert(connectorRoutes).values({ slot: r.slot, ...row }).onConflictDoUpdate({ target: connectorRoutes.slot, set: row });
    }
  });
  if (!routes.some((r) => slotById(r.slot)?.capability === "language")) return NextResponse.json({ ok: true });
  return NextResponse.json({ ok: true, crew: await reapplyCrewModels(d, hubAs(guard.session.token)) });
}
