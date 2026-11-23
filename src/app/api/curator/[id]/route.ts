import { NextResponse } from "next/server";
import { and, eq } from "drizzle-orm";
import { z } from "zod";
import type { Role } from "@/db/access";
import { db } from "@/db/client";
import { isUniqueViolation } from "@/db/errors";
import { curatorCycles, popPrompts, spaces } from "@/db/schema";
import { lockBrain, loadBrain, recordSync, saveBrain } from "@/lib/brain/store";
import { syncBrain } from "@/lib/brain/sync";
import { memberId } from "@/lib/create/store";
import { brainWithUpdate, templateUpdates } from "@/lib/curator/apply";
import { clusterSignals, proposeUpdate, refusal, replayTask, sandboxReplay, type CycleAction, type Replay } from "@/lib/curator/loop";
import { testSetOf } from "@/lib/curator/store";
import { dispatchInspected } from "@/lib/dlp";
import { guardSpaceRow } from "@/lib/guard";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { latestVersions } from "@/lib/pop/library";
import { templatesOf } from "@/lib/pop/store";
import { currentSession } from "@/lib/session";

const Body = z.object({ action: z.enum(["cluster", "replay", "approve", "reject"]) });

const NEEDED: Record<CycleAction, Role> = {
  cluster: "team_lead",
  replay: "team_lead",
  approve: "creative_director",
  reject: "creative_director",
};

// Steps 2 to 4 of a Curator cycle. Only the approval writes into the brain and the templates; the brain then syncs
// to the hub when it can.
export async function POST(req: Request, ctx: { params: Promise<{ id: string }> }) {
  if (!(await currentSession())) return NextResponse.json({ error: "not signed in" }, { status: 401 });
  const id = (await ctx.params).id;
  const parsed = Body.safeParse(await req.json().catch(() => null));
  if (!parsed.success || !/^[0-9a-f-]{36}$/.test(id)) return NextResponse.json({ error: "bad request" }, { status: 400 });
  const action = parsed.data.action;
  const d = db();
  const [found] = await d
    .select({ cycle: curatorCycles, slug: spaces.slug })
    .from(curatorCycles)
    .innerJoin(spaces, eq(spaces.id, curatorCycles.spaceId))
    .where(eq(curatorCycles.id, id));
  if (!found) return NextResponse.json({ error: "no such cycle" }, { status: 404 });
  const guard = await guardSpaceRow(req, found.slug, NEEDED[action]);
  if (!guard.ok) return guard.response;
  const { cycle } = found;
  const { space, session } = guard;
  const why = refusal(cycle, action);
  if (why) return NextResponse.json({ error: why }, { status: 409 });
  const me = await memberId(d, session.login);
  if (!me) return NextResponse.json({ error: "unknown member" }, { status: 403 });
  const stillOpen = and(eq(curatorCycles.id, cycle.id), eq(curatorCycles.status, "open"), eq(curatorCycles.step, cycle.step));

  if (action === "reject") {
    const [row] = await d.update(curatorCycles).set({ status: "rejected", decidedBy: me, decidedAt: new Date() }).where(stillOpen).returning();
    return row ? NextResponse.json(row) : NextResponse.json({ error: "the cycle moved: reload" }, { status: 409 });
  }

  if (action === "cluster") {
    const brain = await loadBrain(d, space);
    const patterns = clusterSignals(cycle.signals, brain.banned);
    if (patterns.length === 0) return NextResponse.json({ error: "no note repeats yet: nothing to update" }, { status: 409 });
    const proposal = proposeUpdate(patterns, latestVersions(await templatesOf(d, space.id)));
    const [row] = await d.update(curatorCycles).set({ step: "cluster", patterns, proposal }).where(stillOpen).returning();
    return row ? NextResponse.json(row) : NextResponse.json({ error: "the cycle moved: reload" }, { status: 409 });
  }

  if (action === "replay") {
    const proposal = cycle.proposal!;
    const testSet = await testSetOf(d, cycle.signals, cycle.patterns.flatMap((p) => p.signalIds));
    if (testSet.length === 0) return NextResponse.json({ error: "the repeated notes have no deliverable text to replay on" }, { status: 409 });
    let replay: Replay;
    if (space.hubProject) {
      // The hub has no route that takes an outside test set into its own Curator replays, so the replay is a task
      // run of the space's project: its text goes through the DLP inspection like every send.
      const project = space.hubProject;
      const hub = hubAs(session.token);
      try {
        const out = await dispatchInspected(hub, project, replayTask(cycle.patterns, proposal, testSet), async (cleared) => {
          const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ task: cleared, title: "Curator replay", input: { cycle: cycle.id, items: testSet.length } }),
          });
          if (!res.ok) throw new HubError(res.status, `the hub refused the replay run (${res.status})`);
          return (await res.json()) as { task_id: number; state: string };
        });
        if (out.status === "blocked") {
          return NextResponse.json({ error: "blocked by the DLP policy", inspection: out.inspection }, { status: 422 });
        }
        replay = { mode: "hub", taskId: out.result.task_id, state: out.result.state, verdict: null };
      } catch (e) {
        const status = e instanceof HubError ? e.status : undefined;
        return NextResponse.json({ error: e instanceof Error ? e.message : "replay failed", hub_status: status }, { status: 502 });
      }
    } else {
      replay = { mode: "sandbox", state: "done", verdict: sandboxReplay(testSet, await loadBrain(d, space), proposal) };
    }
    const [row] = await d.update(curatorCycles).set({ step: "replay", testSet, replay }).where(stillOpen).returning();
    return row ? NextResponse.json(row) : NextResponse.json({ error: "the cycle moved: reload" }, { status: 409 });
  }

  // approve: the claim of the cycle and the writes are one transaction, so two managers cannot apply it twice and a
  // failed write leaves the cycle open. The brain is read under the space's brain lock inside it, so an admin's edit
  // or a sync pull that lands meanwhile is built on, not written over.
  const proposal = cycle.proposal!;
  const done = await d
    .transaction(async (tx) => {
      const [claimed] = await tx
        .update(curatorCycles)
        .set({ step: "approve", status: "approved", decidedBy: me, decidedAt: new Date() })
        .where(stillOpen)
        .returning();
      if (!claimed) return null;
      await lockBrain(tx, space.id);
      const brain = brainWithUpdate(await loadBrain(tx, space), proposal, new Date().toISOString().slice(0, 10));
      await saveBrain(tx, space.id, brain);
      const updates = templateUpdates(await templatesOf(tx, space.id), proposal);
      if (updates.length) {
        await tx.insert(popPrompts).values(updates.map((u) => ({ spaceId: space.id, ...u, note: "Curator update", createdBy: me })));
      }
      return { claimed, brain, updates };
    })
    .catch((e) => {
      // A template saved its next version meanwhile: nothing was written, the cycle stays open.
      if (isUniqueViolation(e)) return null;
      throw e;
    });
  if (!done) return NextResponse.json({ error: "the cycle moved: reload" }, { status: 409 });
  const { claimed: row, brain, updates } = done;
  let sync: { action: string; route?: string; status?: number; message?: string } | null = null;
  if (space.hubProject) {
    try {
      const out = await syncBrain(hubAs(session.token), space.hubProject, space.slug, brain, {
        syncedHash: space.brainSyncedHash,
        syncedVersion: space.brainSyncedVersion,
      });
      if (out.action === "push" || out.action === "none") await recordSync(d, space.id, out.hash, out.version);
      sync = out.action === "unavailable" ? out : { action: out.action, ...(out.action === "conflict" ? { message: out.message } : {}) };
    } catch (e) {
      sync = { action: "error", message: e instanceof Error ? e.message : "sync failed" };
    }
  }
  return NextResponse.json({ ...row, templates: updates.map((u) => ({ slug: u.slug, version: u.version })), sync });
}
