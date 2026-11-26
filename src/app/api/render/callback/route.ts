import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { config } from "@/lib/config";
import { verify } from "@/lib/hmac";
import type { JobView } from "@/lib/render/engine";
import { applyReport } from "@/lib/render/jobs";

export const dynamic = "force-dynamic";

// The render service's report of a job, signed with the shared render token over the timestamp and the raw body
// (the hub's webhook rule). Applied once: a repeated or late report changes nothing.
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
  const { changed } = await applyReport(db(), report);
  return NextResponse.json({ ok: true, changed });
}
