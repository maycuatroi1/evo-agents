import { NextResponse } from "next/server";
import { z } from "zod";
import { db } from "@/db/client";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { requestNodeAccess } from "@/lib/kg/access-request";
import { KgToolError, kgClient } from "@/lib/kg/client";
import { graphContext } from "@/lib/kg/context";
import { nodeDetail } from "@/lib/kg/detail";
import { currentSession } from "@/lib/session";

const Body = z.object({ id: z.string().min(1).max(220), project: z.string().max(200).nullish(), reason: z.string().max(500).default("") });

/** A reader asks to read a locked node: the request lands in the audit log. */
export async function POST(req: Request) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const ctx = await graphContext(db(), session.login, parsed.data.project);
  if (!ctx.project) return NextResponse.json({ error: "none of your brand spaces has a hub project" }, { status: 409 });
  const client = kgClient({ hub: hubAs(session.token), project: ctx.project, login: session.login });
  try {
    const node = await nodeDetail(db(), client, ctx.index, parsed.data.id);
    const out = await requestNodeAccess(db(), { login: session.login, name: session.name ?? session.login }, node, parsed.data.reason);
    return out.ok ? NextResponse.json({ requested: true }, { status: 201 }) : NextResponse.json({ error: out.error }, { status: out.status });
  } catch (e) {
    if (e instanceof KgToolError) return NextResponse.json({ error: "no such node" }, { status: 404 });
    if (e instanceof HubError) return NextResponse.json({ error: e.message }, { status: 502 });
    throw e;
  }
}
