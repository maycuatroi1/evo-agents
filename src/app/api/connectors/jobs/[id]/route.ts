import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { roleIn } from "@/db/access";
import { db } from "@/db/client";
import { connectorCalls, connectorJobs, spaces } from "@/db/schema";
import { currentSession } from "@/lib/session";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// A long job's state for whoever may see its brand space: progress, and the assets once it is done.
export async function GET(_req: Request, ctx: { params: Promise<{ id: string }> }) {
  const session = await currentSession();
  if (!session) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const id = (await ctx.params).id;
  if (!UUID.test(id)) return NextResponse.json({ error: "no such job" }, { status: 404 });
  const d = db();
  const [job] = await d
    .select({
      id: connectorJobs.id,
      connector: connectorJobs.connector,
      model: connectorJobs.model,
      status: connectorJobs.status,
      progress: connectorJobs.progress,
      error: connectorJobs.error,
      space: spaces.slug,
      callStatus: connectorCalls.status,
      assetIds: connectorCalls.assetIds,
      updatedAt: connectorJobs.updatedAt,
    })
    .from(connectorJobs)
    .innerJoin(spaces, eq(spaces.id, connectorJobs.spaceId))
    .innerJoin(connectorCalls, eq(connectorCalls.id, connectorJobs.callId))
    .where(eq(connectorJobs.id, id));
  // The same answer for a job that is not there and one in a space the person may not see.
  if (!job || !(session.admin || (await roleIn(d, session.login, job.space)))) return NextResponse.json({ error: "no such job" }, { status: 404 });
  return NextResponse.json({ ...job, updatedAt: job.updatedAt.toISOString() });
}
