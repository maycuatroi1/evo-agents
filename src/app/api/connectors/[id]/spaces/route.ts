import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { connectorSpaces } from "@/db/schema";
import { spaceBySlug } from "@/lib/create/spaces";
import { reapplyCrewModels } from "@/lib/connectors/crew-sync";
import { hubAs } from "@/lib/connectors/http-api";
import { connectorById } from "@/lib/connectors/registry";
import { guardAdmin } from "@/lib/connectors/overview";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({ space: z.string().min(1).max(80), enabled: z.boolean() });

// Turn a connector on or off for one brand space: a space it is off for can never call it. For a language connector
// the space's crew profiles are written again at once.
export async function PUT(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const id = (await ctx.params).id;
  const c = connectorById(id);
  if (!c) return NextResponse.json({ error: "no such connector" }, { status: 404 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const space = await spaceBySlug(d, parsed.data.space);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  await d
    .insert(connectorSpaces)
    .values({ connector: id, spaceId: space.id, enabled: parsed.data.enabled })
    .onConflictDoUpdate({ target: [connectorSpaces.connector, connectorSpaces.spaceId], set: { enabled: parsed.data.enabled } });
  if (c.route !== "hub") return NextResponse.json({ ok: true });
  return NextResponse.json({ ok: true, crew: await reapplyCrewModels(d, hubAs(guard.session.token), space.id) });
}
