import { NextResponse } from "next/server";
import { sql } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { connectorSettings } from "@/db/schema";
import { reapplyCrewModels } from "@/lib/connectors/crew-sync";
import { hubAs } from "@/lib/connectors/http-api";
import { connectorById, REGIONS } from "@/lib/connectors/registry";
import { guardAdmin } from "@/lib/connectors/overview";
import { aiClosed } from "@/lib/tenant/approval";

const Text = z.string().trim().max(400).nullable();
const Body = z.object({
  region: z.enum(REGIONS).nullable().optional(),
  retainsPrompts: Text.optional(),
  trainsOnData: Text.optional(),
  ipIndemnity: Text.optional(),
  reviewBy: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).nullable().optional(),
  monthlyCapUsd: z.number().min(0).max(1_000_000).nullable().optional(),
  disabled: z.boolean().optional(),
  /** Record an approval as the signed-in admin, or take one back. */
  approve: z.enum(["it", "legal", "region"]).optional(),
  revoke: z.enum(["it", "legal", "region"]).optional(),
});

const COLUMN = { it: "itApproval", legal: "legalApproval", region: "regionApproval" } as const;

// A connector's governance: the contract's terms, the review date, the cap, the switch, and the IT security, Legal
// and region approvals, each with who gave it and when. A language connector's change is written into every brand
// space's crew profiles at once: a revoked model leaves their allowlists now, not at the next Apply.
export async function PATCH(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const id = (await ctx.params).id;
  const c = connectorById(id);
  if (!c) return NextResponse.json({ error: "no such connector" }, { status: 404 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const { approve, revoke, ...fields } = parsed.data;
  if (approve === "region" && !c.regionGate) return NextResponse.json({ error: "this connector needs no region approval" }, { status: 400 });
  const set: Record<string, unknown> = { ...fields, updatedBy: guard.session.login, updatedAt: sql`now()` };
  if (approve) set[COLUMN[approve]] = { by: guard.session.login, at: new Date().toISOString() };
  if (revoke) set[COLUMN[revoke]] = null;
  const d = db();
  await d
    .insert(connectorSettings)
    .values({ connector: id, ...(set as object) })
    .onConflictDoUpdate({ target: connectorSettings.connector, set });
  if (c.route !== "hub") return NextResponse.json({ ok: true });
  return NextResponse.json({ ok: true, crew: await reapplyCrewModels(d, hubAs(guard.session.token)) });
}
