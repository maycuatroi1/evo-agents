import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { syncHubGrants } from "@/lib/access/run-sync";

// Bring the members' hub grants in step with their app roles now, as the workspace's ops identity.
export async function POST(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json(await syncHubGrants(db(), guard.actor));
}
