import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { orgTenancy } from "@/lib/auth/tenancy";
import { checkTenant } from "@/lib/bff";
import { config } from "@/lib/config";
import { hubFetch } from "@/lib/hub";
import { currentSession } from "@/lib/session";
import { streamPath } from "@/lib/stream";
import { currentOrg } from "@/lib/tenant/request";

export const dynamic = "force-dynamic";

export async function GET(req: Request, ctx: { params: Promise<{ kind: string; id: string }> }) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const { kind, id } = await ctx.params;
  const url = new URL(req.url);
  const path = streamPath(kind, id, url.searchParams.get("project"));
  if (!path) return NextResponse.json({ error: "unknown stream" }, { status: 404 });
  const outside = await checkTenant("GET", path, null, await orgTenancy(db(), await currentOrg()));
  if (outside && !outside.ok) return NextResponse.json({ error: outside.error }, { status: outside.status });
  const rest = new URLSearchParams(url.searchParams);
  rest.delete("project");
  const lastId = req.headers.get("last-event-id");
  const upstream = await hubFetch(config().hubUrl, session.token, `${path}${rest.size ? `?${rest}` : ""}`, {
    headers: { Accept: "text/event-stream", ...(lastId ? { "Last-Event-ID": lastId } : {}) },
    signal: req.signal,
  });
  if (!upstream.ok || !upstream.body) {
    return NextResponse.json({ error: "the hub refused the stream" }, { status: upstream.status || 502 });
  }
  // Pipe the hub's bytes through as they arrive; closing the browser's connection aborts the hub's.
  return new Response(upstream.body, {
    headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no" },
  });
}
