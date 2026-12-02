import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad } from "@/lib/access/http";
import { hubAs } from "@/lib/hub-as";
import { SpaceHubError, syncSpaceCrew } from "@/lib/spaces/hub-project";

// The Sync crew button: `pnpm crew:sync` for this one space, as the signed-in admin.
export async function POST(req: Request, ctx: { params: Promise<{ slug: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  try {
    const { slug } = await ctx.params;
    return NextResponse.json({ synced: await syncSpaceCrew(db(), hubAs(guard.session.token), guard.actor, slug) });
  } catch (e) {
    if (e instanceof SpaceHubError) return bad(e.message, e.status);
    throw e;
  }
}
