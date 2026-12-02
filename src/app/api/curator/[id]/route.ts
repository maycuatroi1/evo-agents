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
import { handleOf } from "@/lib/crew/profiles";
import { CURATOR_DEFAULT } from "@/lib/crew/roles";
import { applyAgentLines, compensate, keptOf, named, revertAgentLines } from "@/lib/curator/agents";
import { addedTerms, brainWithout, brainWithUpdate, leadershipBlock, templateReverts, templateUpdates } from "@/lib/curator/apply";
import { withEvidence } from "@/lib/curator/history";
import { groupSignals } from "@/lib/curator/model";
import { nextStrategy, proposeUpdate, refusal, replayTask, sandboxReplay, type Applied, type CycleAction, type Replay } from "@/lib/curator/loop";
import { historyThreads, testSetOf } from "@/lib/curator/store";
import { dispatchInspected } from "@/lib/dlp";
import { guardSpaceRow } from "@/lib/guard";
import { HubError } from "@/lib/hub";
import { hubAs } from "@/lib/hub-as";
import { latestVersions } from "@/lib/pop/library";
import { templatesOf } from "@/lib/pop/store";
import { currentSession } from "@/lib/session";

const Body = z.object({ action: z.enum(["cluster", "replay", "approve", "reject", "revise", "revert"]) });

const NEEDED: Record<CycleAction, Role> = {
  cluster: "team_lead",
  replay: "team_lead",
  approve: "creative_director",
  reject: "creative_director",
  revise: "creative_director",
  revert: "creative_director",
};

type Sync = { action: string; route?: string; status?: number; message?: string } | null;

/** The brain to the hub after an approval or an undo, when the space has a hub project. */
async function pushBrain(
  d: ReturnType<typeof db>,
  token: string,
  space: { id: string; slug: string; hubProject: string | null; brainSyncedHash: string | null; brainSyncedVersion: number | null },
  brain: Parameters<typeof syncBrain>[3],
): Promise<Sync> {
  if (!space.hubProject) return null;
  try {
    const out = await syncBrain(hubAs(token), space.hubProject, space.slug, brain, {
      syncedHash: space.brainSyncedHash,
      syncedVersion: space.brainSyncedVersion,
    });
    if (out.action === "push" || out.action === "none") await recordSync(d, space.id, out.hash, out.version);
    return out.action === "unavailable" ? out : { action: out.action, ...(out.action === "conflict" ? { message: out.message } : {}) };
  } catch (e) {
    return { action: "error", message: e instanceof Error ? e.message : "sync failed" };
  }
}

// Steps 2 to 4 of a Curator cycle, the Creative Director's "try another fix" and the undo of an approved cycle. Only
// the approval writes into the brain, the templates and the agents' instructions, and only the undo takes it back;
// the brain then syncs to the hub when it can.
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
  const moved = () => NextResponse.json({ error: "the cycle moved: reload" }, { status: 409 });

  if (action === "reject") {
    const [row] = await d.update(curatorCycles).set({ status: "rejected", decidedBy: me, decidedAt: new Date() }).where(stillOpen).returning();
    return row ? NextResponse.json(row) : NextResponse.json({ error: "the cycle moved: reload" }, { status: 409 });
  }

  if (action === "cluster") {
    const brain = await loadBrain(d, space);
    // The Curator's model groups the notes through the hub; clusterSignals does when the space has no hub project or
    // the model's answer does not come or does not hold.
    const { patterns: found, by: groupedBy } = await groupSignals(cycle.signals, brain.banned, {
      hub: space.hubProject ? hubAs(session.token) : null,
      project: space.hubProject,
      spaceSlug: space.slug,
      input: { cycle: cycle.id },
    });
    if (found.length === 0) return NextResponse.json({ error: "no note repeats yet: nothing to update" }, { status: 409 });
    // Each pattern with its agents, the hub history's count of its words and its quotes, each through the DLP
    // inspection of the space's hub project.
    const patterns = await withEvidence(found, cycle.signals, {
      hub: space.hubProject ? hubAs(session.token) : null,
      project: space.hubProject,
      threads: await historyThreads(d, space.id),
      since: cycle.read?.from?.slice(0, 10) ?? null,
    });
    const proposal = { ...proposeUpdate(patterns, latestVersions(await templatesOf(d, space.id))), groupedBy };
    const [row] = await d.update(curatorCycles).set({ step: "cluster", patterns, proposal }).where(stillOpen).returning();
    return row ? NextResponse.json(row) : moved();
  }

  if (action === "revise") {
    // Another fix of the same patterns: the next strategy, replayed again before anyone may approve it.
    const strategy = nextStrategy(cycle.proposal!.strategy)!;
    const grouped = cycle.proposal?.groupedBy;
    const proposal = { ...proposeUpdate(cycle.patterns, latestVersions(await templatesOf(d, space.id)), 5, strategy), ...(grouped ? { groupedBy: grouped } : {}) };
    const [row] = await d.update(curatorCycles).set({ step: "cluster", proposal, replay: null, testSet: [] }).where(stillOpen).returning();
    return row ? NextResponse.json(row) : moved();
  }

  if (action === "revert") return revert(d, cycle, space, session.token, me);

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
          // The Curator's own profile of the space runs it (pnpm crew:sync makes it); a project without it yet runs
          // the replay under its default profile.
          const run = (profile: string | null) =>
            hub(`/v1/projects/${encodeURIComponent(project)}/task-runs`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                task: cleared,
                title: "Curator replay",
                ...(profile ? { profile } : {}),
                input: { cycle: cycle.id, items: testSet.length, strategy: proposal.strategy ?? "brain" },
              }),
            });
          let res = await run(handleOf(space.slug, CURATOR_DEFAULT.slug));
          if (res.status === 404) res = await run(null);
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
    return row ? NextResponse.json(row) : moved();
  }

  // approve: the claim of the cycle and the writes are one transaction, so two managers cannot apply it twice and a
  // failed write leaves the cycle open. The brain is read under the space's brain lock inside it, so an admin's edit
  // or a sync pull that lands meanwhile is built on, not written over. The agents' instructions change on the hub
  // last, inside it: a refusal there puts back what it changed and rolls the rest back, and when the commit itself
  // fails the hub changes are put back too, so the hub never keeps a change the cycle does not record. An agent the
  // hub keeps for its admins (a 403) is left out and named, and the rest applies.
  const proposal = cycle.proposal!;
  const lines = proposal.agents ?? [];
  const hub = space.hubProject && lines.length ? hubAs(session.token) : null;
  let refused: string | null = null;
  let needAdmin: string[] = [];
  const changed: Applied["agents"] = [];
  let unsaved: string[] | null = null;
  const done = await d
    .transaction(async (tx) => {
      const day = new Date().toISOString().slice(0, 10);
      await lockBrain(tx, space.id);
      const before = await loadBrain(tx, space);
      const brain = brainWithUpdate(before, proposal, day);
      const updates = templateUpdates(await templatesOf(tx, space.id), proposal);
      const applied: Applied = {
        day,
        banned: addedTerms(before, proposal),
        block: leadershipBlock(proposal, day),
        templates: updates.map((u) => ({ slug: u.slug, version: u.version, fromVersion: u.version - 1 })),
        agents: [],
      };
      const [claimed] = await tx
        .update(curatorCycles)
        .set({ step: "approve", status: "approved", decidedBy: me, decidedAt: new Date(), applied })
        .where(stillOpen)
        .returning();
      if (!claimed) return null;
      await saveBrain(tx, space.id, brain);
      if (updates.length) {
        await tx.insert(popPrompts).values(updates.map((u) => ({ spaceId: space.id, ...u, note: "Curator update", createdBy: me })));
      }
      if (hub && space.hubProject) {
        try {
          const out = await applyAgentLines(hub, space.hubProject, space.slug, lines, (a) => changed.push(a));
          applied.agents = out.agents;
          needAdmin = out.needAdmin;
        } catch (e) {
          // applyAgentLines put its changes back already; what it could not is named.
          changed.length = 0;
          const kept = keptOf(e);
          refused = `${e instanceof Error ? e.message : "the hub refused the agents' update"}: nothing was applied${kept.length ? `, but ${named(kept)} kept the Curator's lines on the hub` : ""}`;
          throw e;
        }
        if (applied.agents.length) await tx.update(curatorCycles).set({ applied }).where(eq(curatorCycles.id, cycle.id));
      }
      return { claimed: { ...claimed, applied }, brain, updates };
    })
    .catch(async (e) => {
      // A template saved its next version meanwhile, the hub refused an agent, or the commit failed after the hub
      // changed (those changes are put back): nothing was written, the cycle stays open.
      if (refused) return null;
      if (changed.length && hub && space.hubProject) {
        unsaved = await compensate(hub, space.hubProject, changed, "before");
        return null;
      }
      if (isUniqueViolation(e)) return null;
      throw e;
    });
  if (refused) return NextResponse.json({ error: refused, hub_status: 502 }, { status: 502 });
  if (unsaved) {
    const kept: string[] = unsaved;
    const error = `the approval could not be saved: nothing was applied${kept.length ? `, but ${named(kept)} kept the Curator's lines on the hub` : ""}`;
    return NextResponse.json({ error }, { status: 500 });
  }
  if (!done) return moved();
  const { claimed: row, brain, updates } = done;
  const sync = await pushBrain(d, session.token, space, brain);
  const skipped =
    lines.length && !space.hubProject
      ? "the space has no hub project: the agents' instructions stay as they are"
      : needAdmin.length
        ? `only an admin of the hub project can change ${named(needAdmin)}: their instructions stay as they are, the rest was applied`
        : null;
  return NextResponse.json({
    ...row,
    templates: updates.map((u) => ({ slug: u.slug, version: u.version })),
    agents: row.applied.agents.map((a) => a.handle),
    ...(skipped ? { agentsSkipped: skipped } : {}),
    ...(needAdmin.length ? { needAdmin } : {}),
    sync,
  });
}

/** The undo of an approved cycle, in one transaction like the approval: the terms it added and the block it
 * appended leave the brain, each template it moved gets a next version with the text before it, and each agent's
 * instructions go back on the hub. What was edited since the approval keeps the edit and is named as left. */
async function revert(
  d: ReturnType<typeof db>,
  cycle: typeof curatorCycles.$inferSelect,
  space: Parameters<typeof pushBrain>[2] & { name: string },
  token: string,
  me: string,
) {
  const applied = cycle.applied!;
  const hub = space.hubProject && applied.agents.length ? hubAs(token) : null;
  let refused: string | null = null;
  const changed: Applied["agents"] = [];
  let unsaved: string[] | null = null;
  const done = await d
    .transaction(async (tx) => {
      const [claimed] = await tx
        .update(curatorCycles)
        .set({ status: "reverted", revertedBy: me, revertedAt: new Date() })
        .where(and(eq(curatorCycles.id, cycle.id), eq(curatorCycles.status, "approved")))
        .returning();
      if (!claimed) return null;
      await lockBrain(tx, space.id);
      const brain = brainWithout(await loadBrain(tx, space), applied);
      await saveBrain(tx, space.id, brain);
      const { back, left } = templateReverts(await templatesOf(tx, space.id), applied);
      if (back.length) {
        await tx.insert(popPrompts).values(back.map((u) => ({ spaceId: space.id, ...u, note: "Curator undo", createdBy: me })));
      }
      let agents = { reverted: [] as string[], left: [] as string[], needAdmin: [] as string[] };
      if (hub && space.hubProject) {
        try {
          agents = await revertAgentLines(hub, space.hubProject, applied.agents, (a) => changed.push(a));
        } catch (e) {
          // revertAgentLines gave the agents it had put back the approval's text again; what it could not is named.
          changed.length = 0;
          const kept = keptOf(e);
          refused = `${e instanceof Error ? e.message : "the hub refused the agents' undo"}: nothing was undone${kept.length ? `, but ${named(kept)} lost the Curator's lines on the hub` : ""}`;
          throw e;
        }
      }
      return {
        claimed,
        brain,
        templates: back.map((b) => ({ slug: b.slug, version: b.version })),
        left: [...left, ...agents.left, ...agents.needAdmin],
        agents: agents.reverted,
        needAdmin: agents.needAdmin,
      };
    })
    .catch(async (e) => {
      if (refused) return null;
      if (changed.length && hub && space.hubProject) {
        unsaved = await compensate(hub, space.hubProject, changed, "after");
        return null;
      }
      if (isUniqueViolation(e)) return null;
      throw e;
    });
  if (refused) return NextResponse.json({ error: refused, hub_status: 502 }, { status: 502 });
  if (unsaved) {
    const kept: string[] = unsaved;
    const error = `the undo could not be saved: nothing was undone${kept.length ? `, but ${named(kept)} lost the Curator's lines on the hub` : ""}`;
    return NextResponse.json({ error }, { status: 500 });
  }
  if (!done) return NextResponse.json({ error: "the cycle moved: reload" }, { status: 409 });
  const sync = await pushBrain(d, token, space, done.brain);
  return NextResponse.json({
    ...done.claimed,
    templates: done.templates,
    agents: done.agents,
    left: done.left,
    ...(done.needAdmin.length
      ? { needAdmin: done.needAdmin, agentsSkipped: `only an admin of the hub project can change ${named(done.needAdmin)}: they keep the Curator's lines` }
      : {}),
    sync,
  });
}
