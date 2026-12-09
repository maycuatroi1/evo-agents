import { NextResponse } from "next/server";
import { controlDb } from "@/db/control/client";
import { listProviderKeys } from "@/lib/platform/provider-keys";
import { guardPlatform } from "@/lib/platform/http";

// Which providers the platform holds a key for, and since when: never a key (platform admins only).
export async function GET(req: Request) {
  const guard = await guardPlatform(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ keys: await listProviderKeys(controlDb()) }, { headers: { "Cache-Control": "no-store" } });
}
