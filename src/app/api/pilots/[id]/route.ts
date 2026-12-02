import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body } from "@/lib/access/http";
import { pilotCsv } from "@/lib/pilot/metrics";
import { getPilot, pilotReport, PilotError, savePilot } from "@/lib/pilot/store";
import { readPilotInput } from "../input";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A date of the query, or the fallback when the query has none. */
function when(v: string | null, fallback: Date): Date | null {
  if (!v) return fallback;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
}

// The report of a pilot over its spaces and a date range (default: the pilot's own), as JSON or, with format=csv, as
// a CSV file (GET); the pilot's settings (PUT). Admins of the app only.
export async function GET(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const id = (await ctx.params).id;
  const pilot = UUID.test(id) ? await getPilot(db(), id) : null;
  if (!pilot) return bad("no such pilot", 404);
  const url = new URL(req.url);
  const from = when(url.searchParams.get("from"), pilot.startsOn);
  const to = when(url.searchParams.get("to"), pilot.endsOn);
  if (!from || !to || !(from < to)) return bad("bad date range");
  const report = await pilotReport(db(), pilot, from, to);
  if (url.searchParams.get("format") === "csv") {
    return new NextResponse(pilotCsv(report), {
      headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": `attachment; filename="pilot-${pilot.id.slice(0, 8)}.csv"` },
    });
  }
  return NextResponse.json({ pilot, report }, { headers: { "Cache-Control": "no-store" } });
}

export async function PUT(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const id = (await ctx.params).id;
  const b = await body(req);
  if (!b || !UUID.test(id)) return bad("bad request");
  try {
    return NextResponse.json({ pilot: await savePilot(db(), guard.session.login, readPilotInput(b), id) });
  } catch (e) {
    if (e instanceof PilotError) return bad(e.message, e.status);
    throw e;
  }
}
