import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { spaces } from "@/db/schema";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body, str } from "@/lib/access/http";
import { listPilots, PilotError, savePilot } from "@/lib/pilot/store";
import { readPilotInput } from "./input";

// The Pilot screen's pilots (GET) and a new one (POST). Admins of the app only.

export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const d = db();
  const [pilots, all] = await Promise.all([listPilots(d), d.select({ id: spaces.id, slug: spaces.slug, name: spaces.name }).from(spaces)]);
  return NextResponse.json({ pilots, spaces: all }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  if (!b || !str(b.name, 120)) return bad("name: 1 to 120 characters");
  try {
    const input = readPilotInput(b);
    return NextResponse.json({ pilot: await savePilot(db(), guard.session.login, input) }, { status: 201 });
  } catch (e) {
    if (e instanceof PilotError) return bad(e.message, e.status);
    throw e;
  }
}
