import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body } from "@/lib/access/http";
import { hubAs } from "@/lib/hub-as";
import { SpaceHubError, setHubProject } from "@/lib/spaces/hub-project";

// Bind a space to a hub project (an empty name unbinds it). The hub is asked as the signed-in admin: the project must
// exist and they must be able to manage it.
export async function PUT(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  if (typeof b?.project !== "string") return bad("project is required");
  try {
    const { slug } = await ctx.params;
    return NextResponse.json(await setHubProject(db(), hubAs(guard.session.token), guard.actor, slug, b.project));
  } catch (e) {
    if (e instanceof SpaceHubError) return bad(e.message, e.status);
    throw e;
  }
}
