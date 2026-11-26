import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { bucket } from "@/lib/dam/bucket";
import { applyWebhook, serviceDeps } from "@/lib/connectors/jobs";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MAX_BODY = 256 * 1024;

// A provider's callback when a long job ends (Kling, Luma, fal.ai, Replicate). No session: the job's own token in the
// URL is the proof, compared against its stored hash. The callback only makes the job due: the worker reads the
// result from the provider's API, never from this body. The answer says nothing of the job to a caller without it.
export async function POST(req: Request, ctx: { params: Promise<{ job: string }> }) {
  const jobId = (await ctx.params).job;
  const token = new URL(req.url).searchParams.get("token") ?? "";
  if (!UUID.test(jobId) || token.length < 16 || token.length > 128) return NextResponse.json({ error: "denied" }, { status: 403 });
  const raw = await req.text();
  if (raw.length > MAX_BODY) return NextResponse.json({ error: "too large" }, { status: 413 });
  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch {
    return NextResponse.json({ error: "bad request" }, { status: 400 });
  }
  const d = db();
  const out = await applyWebhook(serviceDeps(d, bucket, null), d, jobId, token, body);
  if (out === "denied") return NextResponse.json({ error: "denied" }, { status: 403 });
  // Queued for the worker, or not this job's news: the provider need not send it again.
  return NextResponse.json({ ok: true, result: out });
}
