import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { guardSpace } from "@/lib/guard";
import { forgetProject } from "@/lib/kg/client";
import { graphSpace, prepareSpaceChat, syncSpaceGraph } from "@/lib/kg/store";

type Ctx = { params: Promise<{ slug: string }> };

/** Write the space's typed documents to the enterprise graph, after making its audience chat equal to its members.
 * A team lead and above; the hub decides with their own session whether the docs route takes them. */
export async function POST(req: Request, ctx: Ctx) {
  const slug = (await ctx.params).slug;
  const guard = await guardSpace(req, slug, "team_lead");
  if (!guard.ok) return guard.response;
  const space = await graphSpace(db(), slug);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  if (!space.hubProject) return NextResponse.json({ error: "the space has no hub project" }, { status: 409 });
  const hub = hubAs(guard.session.token);
  try {
    const chat = await prepareSpaceChat(db(), hub, space);
    const result = await syncSpaceGraph(db(), hub, space);
    forgetProject(space.hubProject);
    const counts = { written: 0, unchanged: 0, failed: 0 };
    for (const o of result.outcomes) counts[o.action] += 1;
    return NextResponse.json(
      {
        status: result.status,
        documents: result.documents,
        ...counts,
        chat: { id: chat.chatId, created: chat.created, ...(chat.reconciled ?? {}) },
        ...(result.status === "unavailable" ? { route: result.route, code: result.code, message: result.message } : {}),
      },
      { status: result.status === "unavailable" ? 503 : 200 },
    );
  } catch (e) {
    if (e instanceof HubError) return NextResponse.json({ error: e.message }, { status: 502 });
    throw e;
  }
}
