import { NextResponse } from "next/server";
import { checkProxy } from "@/lib/bff";
import { config } from "@/lib/config";
import { hubFetch } from "@/lib/hub";
import { currentSession } from "@/lib/session";

type Ctx = { params: Promise<{ path: string[] }> };

async function proxy(req: Request, ctx: Ctx) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const { path } = await ctx.params;
  const verdict = checkProxy(req, path, new URL(req.url).search);
  if (!verdict.ok) return NextResponse.json({ error: verdict.error }, { status: verdict.status });
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const res = await hubFetch(config().hubUrl, session.token, verdict.path, {
    method: req.method,
    headers: { "Content-Type": req.headers.get("content-type") ?? "application/json" },
    body: hasBody ? await req.text() : undefined,
  });
  return new Response(res.body, {
    status: res.status,
    headers: { "Content-Type": res.headers.get("content-type") ?? "application/json", "Cache-Control": "no-store" },
  });
}

export { proxy as GET, proxy as POST, proxy as PUT, proxy as PATCH, proxy as DELETE };
