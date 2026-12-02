import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { config } from "@/lib/config";
import { verify } from "@/lib/hmac";
import type { JobView } from "@/lib/render/engine";
import { applyReport, parseSpecId } from "@/lib/render/jobs";
import { runInOrg } from "@/lib/tenant/context";
import { directory, servedOrg } from "@/lib/tenant/directory";

export const dynamic = "force-dynamic";

// The render service's report of a job, signed with the shared render token over the timestamp and the raw body
// (the hub's webhook rule). Applied once: a repeated or late report changes nothing. It reaches the app's internal
// address, where no host names an organization: the job's id does, and the report is applied in that organization's
// database alone.
export async function POST(req: Request) {
  const render = config().render;
  if (!render) return NextResponse.json({ error: "no render service" }, { status: 404 });
  const body = await req.text();
  if (body.length > 10_000 || !verify(render.token, req.headers.get("x-render-timestamp"), body, req.headers.get("x-render-signature"))) {
    return NextResponse.json({ error: "bad signature" }, { status: 401 });
  }
  let report: JobView;
  try {
    report = JSON.parse(body) as JobView;
  } catch {
    return NextResponse.json({ error: "bad request" }, { status: 400 });
  }
  const statuses = ["queued", "running", "done", "failed"];
  if (typeof report.id !== "string" || !statuses.includes(report.status) || typeof report.progress !== "number") {
    return NextResponse.json({ error: "bad request" }, { status: 400 });
  }
  const named = parseSpecId(report.id);
  if (!named) return NextResponse.json({ error: "bad request" }, { status: 400 });
  if (!named.org) return NextResponse.json({ ok: true, ...(await applyReport(db(), report)) });
  const org = await servedOrg(await directory(), named.org);
  if (!org) return NextResponse.json({ error: "no such organization" }, { status: 404 });
  const { changed } = await runInOrg(org, () => applyReport(db(), report));
  return NextResponse.json({ ok: true, changed });
}
