import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { KgToolError, kgClient } from "@/lib/kg/client";
import { graphContext } from "@/lib/kg/context";
import { nodeDetail } from "@/lib/kg/detail";
import { currentSession } from "@/lib/session";

/** One node of the graph as the signed-in person may see it: locked, or with its attributes and links. */
export async function GET(req: Request) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const url = new URL(req.url);
  const id = url.searchParams.get("id") ?? "";
  if (!id || id.length > 220) return NextResponse.json({ error: "name a node" }, { status: 400 });
  const ctx = await graphContext(db(), session.login, url.searchParams.get("project"));
  if (!ctx.project) return NextResponse.json({ error: "none of your brand spaces has a hub project" }, { status: 409 });
  const client = kgClient({ hub: hubAs(session.token), project: ctx.project, login: session.login });
  try {
    const detail = await nodeDetail(db(), client, ctx.index, id);
    if (!detail) return NextResponse.json({ error: "no such node" }, { status: 404 });
    return NextResponse.json({ node: detail });
  } catch (e) {
    if (e instanceof KgToolError) return NextResponse.json({ error: "no such node" }, { status: 404 });
    if (e instanceof HubError) return NextResponse.json({ error: e.message }, { status: 502 });
    throw e;
  }
}
