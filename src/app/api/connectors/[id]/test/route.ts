import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { spaceBySlug } from "@/lib/create/spaces";
import { bucket } from "@/lib/dam/bucket";
import { callAnswer, failure, hubAs, memberIdOf } from "@/lib/connectors/http-api";
import { serviceDeps } from "@/lib/connectors/jobs";
import { guardAdmin } from "@/lib/connectors/overview";
import { adapterConnector } from "@/lib/connectors/registry";
import { governedCall } from "@/lib/connectors/service";
import { refuseWithout } from "@/lib/access/guard";
import { aiClosed } from "@/lib/tenant/approval";

const Body = z.object({ space: z.string().min(1).max(80), model: z.string().min(1).max(120), prompt: z.string().trim().min(1).max(4000) });

// An admin's test call: the same gate and DLP inspection as an agent's, on the connector alone (no fallback).
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardAdmin(req);
  if (!guard.ok) return guard.response;
  const refused = await refuseWithout(guard.session, "connector", `${(await ctx.params).id}: test`);
  if (refused) return refused;
  const id = (await ctx.params).id;
  const c = adapterConnector(id);
  if (!c) return NextResponse.json({ error: "a language model is tested on the hub" }, { status: 404 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || !c.models.some((m) => m.id === parsed.data.model)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const d = db();
  const space = await spaceBySlug(d, parsed.data.space);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  const memberId = await memberIdOf(d, guard.session.login);
  if (!memberId) return NextResponse.json({ error: "sign in to the workspace once before testing" }, { status: 409 });
  try {
    const out = await governedCall(serviceDeps(d, bucket, hubAs(guard.session.token)), {
      target: { connector: id, model: parsed.data.model },
      spaceId: space.id,
      hubProject: space.hubProject,
      prompt: parsed.data.prompt,
      level: "internal",
      login: guard.session.login,
      memberId,
    });
    return callAnswer(out);
  } catch (e) {
    return failure(e);
  }
}
