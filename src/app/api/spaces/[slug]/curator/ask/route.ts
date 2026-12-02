import { NextResponse } from "next/server";
import { desc, eq } from "drizzle-orm";
import { z } from "zod";
import { db } from "@/db/client";
import { curatorCycles } from "@/db/schema";
import { inspectQuote, searchHistory, threadOfRun, unmark } from "@/lib/curator/history";
import { QUOTES_PER_PATTERN, type Quote } from "@/lib/curator/loop";
import { historyThreads } from "@/lib/curator/store";
import { guardSpaceRow } from "@/lib/guard";
import { hubAs } from "@/lib/hub-as";
import { aiClosed } from "@/lib/tenant/approval";

type Ctx = { params: Promise<{ slug: string }> };

const Body = z.object({ q: z.string().trim().min(2).max(300) });

/** Ask Curator: where the words come up in the crew's history. With a hub project, the hub's history search of its
 * runs and chats, the hits that point to a thread of the space quoted through the DLP inspection; without one, the
 * count of the latest cycle's notes that hold the words, their text withheld. */
export async function POST(req: Request, ctx: Ctx) {
  const closed = await aiClosed();
  if (closed) return closed;
  const guard = await guardSpaceRow(req, (await ctx.params).slug, "team_lead");
  if (!guard.ok) return guard.response;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const q = parsed.data.q;
  const d = db();
  const project = guard.space.hubProject;
  if (project) {
    const hub = hubAs(guard.session.token);
    const found = await searchHistory(hub, project, q, { limit: 20 }).catch(() => null);
    if (!found) return NextResponse.json({ q, mode: "hub", total: null, quotes: [] });
    const runs = threadOfRun(await historyThreads(d, guard.space.id));
    const picked = found.hits
      .map((h) => ({ h, where: h.run_id !== null ? runs.get(h.run_id) : undefined }))
      .filter((x) => x.where)
      .slice(0, QUOTES_PER_PATTERN);
    const quotes: Quote[] = await Promise.all(
      picked.map(({ h, where }) =>
        inspectQuote(hub, project, {
          signalId: `hub:${h.evidence ?? h.run_id}`,
          source: "hub",
          campaignId: where!.campaignId,
          threadId: where!.threadId,
          agent: null,
          at: h.at ? Date.parse(h.at) : null,
          text: unmark(h.text),
        }),
      ),
    );
    return NextResponse.json({ q, mode: "hub", total: found.total, quotes });
  }
  const [latest] = await d
    .select({ signals: curatorCycles.signals })
    .from(curatorCycles)
    .where(eq(curatorCycles.spaceId, guard.space.id))
    .orderBy(desc(curatorCycles.createdAt))
    .limit(1);
  const words = q.toLowerCase();
  const hits = (latest?.signals ?? []).filter((s) => s.text.toLowerCase().includes(words));
  const quotes = await Promise.all(
    hits.slice(0, QUOTES_PER_PATTERN).map((s) =>
      inspectQuote(null, null, { signalId: s.id, source: s.source, campaignId: s.campaignId, threadId: s.threadId ?? null, agent: s.agent ?? null, at: s.at ?? null, text: s.text }),
    ),
  );
  return NextResponse.json({ q, mode: "local", total: hits.length, quotes });
}
