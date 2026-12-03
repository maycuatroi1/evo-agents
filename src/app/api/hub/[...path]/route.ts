import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { orgTenancy } from "@/lib/auth/tenancy";
import { checkProxy, checkTenant } from "@/lib/bff";
import { config } from "@/lib/config";
import { hubFetch } from "@/lib/hub";
import { currentSession } from "@/lib/session";
import { aiOpen, pendingApproval } from "@/lib/tenant/approval";
import { currentOrg } from "@/lib/tenant/request";
import { SAFE_METHODS } from "@/lib/same-origin";

type Ctx = { params: Promise<{ path: string[] }> };

async function proxy(req: Request, ctx: Ctx) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const { path } = await ctx.params;
  const verdict = checkProxy(req, path, new URL(req.url).search);
  if (!verdict.ok) return NextResponse.json({ error: verdict.error }, { status: verdict.status });
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const text = hasBody ? await req.text() : undefined;
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = null;
  }
  const org = await currentOrg();
  // Until the platform approves the organization, the hub is read through the BFF and never written to.
  if (!SAFE_METHODS.has(req.method) && !aiOpen(org)) return pendingApproval();
  // The hub knows no organizations: the BFF keeps the call to this organization's projects and members.
  const outside = await checkTenant(req.method, verdict.path, parsed, await orgTenancy(db(), org));
  if (outside && !outside.ok) return NextResponse.json({ error: outside.error }, { status: outside.status });
  const res = await hubFetch(config().hubUrl, session.token, verdict.path, {
    method: req.method,
    headers: { "Content-Type": req.headers.get("content-type") ?? "application/json" },
    body: text,
  });
  return new Response(res.body, {
    status: res.status,
    headers: { "Content-Type": res.headers.get("content-type") ?? "application/json", "Cache-Control": "no-store" },
  });
}

export { proxy as GET, proxy as POST, proxy as PUT, proxy as PATCH, proxy as DELETE };
