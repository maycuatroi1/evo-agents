import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { guardSpace } from "@/lib/guard";
import { forgetProject } from "@/lib/kg/client";
import { opsIdentity } from "@/lib/kg/ops";
import { graphSpace, prepareSpaceChat, syncSpaceGraph } from "@/lib/kg/store";

type Ctx = { params: Promise<{ slug: string }> };

/** Write the space's typed documents to the enterprise graph, after making its audience chat equal to its members.
 * A team lead and above. The chat is made and changed by the workspace's ops identity only (src/lib/kg/audience.ts),
 * the documents are written with the lead's own session, which the hub's docs route decides on. When someone who
 * left the space is still in the chat, the answer is 502 with `access: "not-revoked"`, never a success. */
export async function POST(req: Request, ctx: Ctx) {
  const slug = (await ctx.params).slug;
  const guard = await guardSpace(req, slug, "team_lead");
  if (!guard.ok) return guard.response;
  const space = await graphSpace(db(), slug);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  if (!space.hubProject) return NextResponse.json({ error: "the space has no hub project" }, { status: 409 });
  try {
    const ops = await opsIdentity();
    if (!ops) {
      return NextResponse.json(
        { error: "the workspace has no ops identity (EVO_HUB_TOKEN) to keep the audience chat: run pnpm kg:sync", code: "no-ops" },
        { status: 409 },
      );
    }
    const chat = await prepareSpaceChat(db(), ops, space);
    const result = await syncSpaceGraph(db(), hubAs(guard.session.token), space);
    forgetProject(space.hubProject);
    const counts = { written: 0, unchanged: 0, failed: 0 };
    for (const o of result.outcomes) counts[o.action] += 1;
    const notRevoked = chat.reconciled?.notRevoked.map((r) => r.login) ?? [];
    // A replaced chat stays the audience of every document not yet written with the new one.
    const staleAudience = Boolean(chat.replaced) && (result.status !== "done" || counts.failed > 0);
    const revoked = !notRevoked.length && !staleAudience;
    return NextResponse.json(
      {
        status: result.status,
        documents: result.documents,
        ...counts,
        access: revoked ? "revoked" : "not-revoked",
        notRevoked,
        staleAudience,
        chat: {
          id: chat.chatId,
          created: chat.created,
          ...(chat.replaced ? { replaced: chat.replaced.chatId } : {}),
          ...(chat.reconciled ?? {}),
        },
        ...(result.status === "unavailable" ? { route: result.route, code: result.code, message: result.message } : {}),
      },
      { status: !revoked ? 502 : result.status === "unavailable" ? 503 : 200 },
    );
  } catch (e) {
    if (e instanceof HubError) return NextResponse.json({ error: e.message }, { status: 502 });
    throw e;
  }
}
