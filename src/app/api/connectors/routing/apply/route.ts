import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { spaceBySlug } from "@/lib/create/spaces";
import { applyRoutingToSpace } from "@/lib/connectors/crew-sync";
import { failure, hubAs } from "@/lib/connectors/http-api";
import { guardAdmin } from "@/lib/connectors/overview";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({ space: z.string().min(1).max(80) });

// Write the Routing table's language models into the space's crew profiles on the hub: each agent's model
// allowlist gets its primary then its fallback, or the fallback first when the primary may not run now (not
// approved, its cap spent). The hub's runtime runs the first of the list. A role whose every routed model is refused
// gets an empty allowlist and is named in `blocked`: the answer is not `ok` then.
export async function POST(req: Request) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const space = await spaceBySlug(d, parsed.data.space);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  if (!space.hubProject) return NextResponse.json({ error: "this space has no hub project" }, { status: 409 });
  try {
    const out = await applyRoutingToSpace(d, hubAs(guard.session.token), { id: space.id, hubProject: space.hubProject });
    return NextResponse.json({ ok: out.blocked.length === 0, ...out });
  } catch (e) {
    return failure(e);
  }
}
