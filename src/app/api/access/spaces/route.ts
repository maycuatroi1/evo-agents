import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { listSpaceHubs } from "@/lib/spaces/hub-project";

// The Spaces tab: each brand space and the hub project it is bound to.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ spaces: await listSpaceHubs(db()) }, { headers: { "Cache-Control": "no-store" } });
}
