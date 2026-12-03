import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { actorOf } from "@/lib/access/store";
import { bucket } from "@/lib/dam/bucket";
import { guardSpaceRow } from "@/lib/guard";
import { attachDoc, brainDraftOf, editDoc, knowledgeOf, promptKnowledgeOf } from "@/lib/knowledge/store";

type Ctx = { params: Promise<{ slug: string }> };

/** The space's knowledge with its lifecycle: layers, documents, Drive files and P.O.P versions, each with its status,
 * its window and whether the agents read it now; the brain's draft; and what the crew's prompts leave out. */
export async function GET(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "viewer");
  if (!guard.ok) return guard.response;
  const d = db();
  const [items, draft, prompt] = [await knowledgeOf(d, guard.space.id), await brainDraftOf(d, guard.space.id), await promptKnowledgeOf(d, guard.space.id)];
  return NextResponse.json({ items, draft, prompt: { included: prompt.included, excluded: prompt.excluded }, role: guard.role });
}

const Attach = z.union([
  z.object({ assetId: z.string().uuid(), title: z.string().trim().max(200).optional() }),
  z.object({ driveFileId: z.string().uuid(), title: z.string().trim().max(200).optional() }),
]);

/** Attach a document (an asset, or a Drive file) to the space's knowledge, as a draft for the Creative Director. */
export async function POST(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Attach.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "name an asset or a Drive file" }, { status: 400 });
  const d = db();
  const actor = await actorOf(d, guard.session.login);
  const out = await attachDoc(d, await bucket(), guard.space.id, parsed.data, { memberId: actor.id, login: actor.login, name: actor.name, role: guard.role });
  if (!out.ok) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json(out, { status: 201 });
}

const Edit = z.object({ id: z.string().uuid(), title: z.string().trim().max(200).optional(), text: z.string().max(200_000) });

/** Edit a document's text: a new draft; the approved one stays what the agents read until this one is approved. */
export async function PATCH(req: Request, ctx: Ctx) {
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "member");
  if (!guard.ok) return guard.response;
  const parsed = Edit.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const actor = await actorOf(d, guard.session.login);
  const out = await editDoc(d, guard.space.id, parsed.data.id, parsed.data, { memberId: actor.id, login: actor.login, name: actor.name, role: guard.role });
  if (!out.ok) return NextResponse.json({ error: out.error }, { status: out.status });
  return NextResponse.json(out);
}
