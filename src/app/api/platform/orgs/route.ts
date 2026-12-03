import { NextResponse } from "next/server";
import { controlDb } from "@/db/control/client";
import { listOrgs } from "@/lib/platform/approve";
import { guardPlatform } from "@/lib/platform/http";

// The console's list of organizations and their status.
export async function GET(req: Request) {
  const guard = await guardPlatform(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ orgs: await listOrgs(controlDb()) }, { headers: { "Cache-Control": "no-store" } });
}
