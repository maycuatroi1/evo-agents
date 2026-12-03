import { NextResponse } from "next/server";
import { eq, sql } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { connectorKeys } from "@/db/schema";
import { adapterConnector } from "@/lib/connectors/registry";
import { guardAdmin } from "@/lib/connectors/overview";
import { VaultError, currentVault } from "@/lib/connectors/vault";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({ fields: z.record(z.string(), z.string().trim().min(1).max(8192)) });

// Add or rotate a connector's key, sealed under the organization's key at once; remove it. The answer never holds
// the key, and nothing here logs it. A language model's key is a provider account on the hub, not here.
export async function PUT(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const id = (await ctx.params).id;
  const c = adapterConnector(id);
  if (!c) return NextResponse.json({ error: "this connector keeps no key here" }, { status: 404 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const names = c.keyFields.map((f) => f.name);
  const given = parsed.data.fields;
  if (Object.keys(given).length !== names.length || !names.every((n) => given[n])) {
    return NextResponse.json({ error: `the key takes ${names.join(", ")}` }, { status: 400 });
  }
  let sealed;
  try {
    sealed = (await currentVault()).seal(id, Object.fromEntries(names.map((n) => [n, given[n]!])));
  } catch (e) {
    if (e instanceof VaultError) return NextResponse.json({ error: e.message }, { status: 503 });
    throw e;
  }
  const d = db();
  const [had] = await d.select({ c: connectorKeys.connector }).from(connectorKeys).where(eq(connectorKeys.connector, id));
  await d
    .insert(connectorKeys)
    .values({ connector: id, box: sealed.box, masterId: sealed.masterId, addedBy: guard.session.login })
    .onConflictDoUpdate({ target: connectorKeys.connector, set: { box: sealed.box, masterId: sealed.masterId, rotatedAt: sql`now()` } });
  return NextResponse.json({ ok: true, rotated: !!had });
}

export async function DELETE(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const id = (await ctx.params).id;
  if (!adapterConnector(id)) return NextResponse.json({ error: "this connector keeps no key here" }, { status: 404 });
  await db().delete(connectorKeys).where(eq(connectorKeys.connector, id));
  return NextResponse.json({ ok: true });
}
