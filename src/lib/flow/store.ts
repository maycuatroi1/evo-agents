import { and, desc, eq, inArray } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, flowProposals, flowRuns, flows, members, spaceMembers, spaces } from "@/db/schema";
import type { Campaign } from "../create/store";
import { FlowError, emptyGraph, readGraph, type FlowGraph } from "./graph";
import { ProposalOps, type Proposal } from "./proposals";
import type { NodeResults, RunOutcome } from "./run";

// A campaign's Flow on Postgres. A change of the graph is made under the flow's row lock and counts a revision; a
// save that names an older revision than the stored one is refused, so two people editing the canvas do not lose
// each other's work. A run never holds the lock: it reads the graph of one revision and keeps its results apart.

export type FlowRow = typeof flows.$inferSelect;

export async function flowOf(db: Db, campaignId: string): Promise<FlowRow | null> {
  const [row] = await db.select().from(flows).where(eq(flows.campaignId, campaignId));
  return row ?? null;
}

/** The campaigns of the person's spaces, each with the size of its flow, for the Flow rail item. */
export async function flowsOf(db: Db, hubLogin: string) {
  const mine = db
    .select({ id: spaceMembers.spaceId })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .where(eq(members.hubLogin, hubLogin));
  const rows = await db
    .select({ id: campaigns.id, title: campaigns.title, space: spaces.name, graph: flows.graph })
    .from(campaigns)
    .innerJoin(spaces, eq(spaces.id, campaigns.spaceId))
    .leftJoin(flows, eq(flows.campaignId, campaigns.id))
    .where(inArray(campaigns.spaceId, mine))
    .orderBy(desc(campaigns.createdAt))
    .limit(200);
  return rows.map((r) => ({ id: r.id, title: r.title, space: r.space, nodes: r.graph ? readGraph(r.graph).nodes.length : 0 }));
}

/** The campaign's flow, made empty on first use. */
export async function ensureFlow(db: Db, campaign: Campaign, memberId: string): Promise<FlowRow> {
  const found = await flowOf(db, campaign.id);
  if (found) return found;
  await db
    .insert(flows)
    .values({ campaignId: campaign.id, spaceId: campaign.spaceId, graph: emptyGraph() as unknown as Record<string, unknown>, createdBy: memberId })
    .onConflictDoNothing({ target: flows.campaignId });
  return (await flowOf(db, campaign.id))!;
}

/** Change the graph under the row lock: `fn` gets it as it is now. With `revision`, a save made on an older one is
 * refused with 409. */
export async function changeFlow(db: Db, flowId: string, fn: (g: FlowGraph) => FlowGraph, revision?: number): Promise<FlowRow> {
  return db.transaction(async (tx) => {
    const [row] = await tx.select().from(flows).where(eq(flows.id, flowId)).for("update");
    if (!row) throw new FlowError(404, "no such flow");
    if (revision !== undefined && revision !== row.revision) throw new FlowError(409, "the canvas changed since you opened it: reload it");
    const graph = fn(readGraph(row.graph));
    const [next] = await tx
      .update(flows)
      .set({ graph: graph as unknown as Record<string, unknown>, revision: row.revision + 1, updatedAt: new Date() })
      .where(eq(flows.id, flowId))
      .returning();
    return next!;
  });
}

export type RunRow = typeof flowRuns.$inferSelect;

/** The flow's runs, newest first, with who started each. */
export async function runsOf(db: Db, flowId: string, n = 20) {
  return db
    .select({
      id: flowRuns.id,
      revision: flowRuns.revision,
      status: flowRuns.status,
      estimateUsd: flowRuns.estimateUsd,
      costUsd: flowRuns.costUsd,
      made: flowRuns.made,
      nodes: flowRuns.nodes,
      createdAt: flowRuns.createdAt,
      finishedAt: flowRuns.finishedAt,
      by: members.displayName,
    })
    .from(flowRuns)
    .innerJoin(members, eq(members.id, flowRuns.startedBy))
    .where(eq(flowRuns.flowId, flowId))
    .orderBy(desc(flowRuns.createdAt))
    .limit(n);
}

/** Each node's latest result: the last run holds every node it read, kept or made again. */
export async function lastResults(db: Db, flowId: string): Promise<{ runId: string | null; nodes: NodeResults }> {
  const [row] = await db.select({ id: flowRuns.id, nodes: flowRuns.nodes }).from(flowRuns).where(eq(flowRuns.flowId, flowId)).orderBy(desc(flowRuns.createdAt)).limit(1);
  return { runId: row?.id ?? null, nodes: (row?.nodes ?? {}) as unknown as NodeResults };
}

export async function startRun(db: Db, flow: FlowRow, memberId: string): Promise<string> {
  const [row] = await db.insert(flowRuns).values({ flowId: flow.id, revision: flow.revision, startedBy: memberId }).returning({ id: flowRuns.id });
  return row!.id;
}

export async function finishRun(db: Db, runId: string, out: RunOutcome): Promise<void> {
  await db
    .update(flowRuns)
    .set({ status: out.status, costUsd: out.costUsd, estimateUsd: out.estimateUsd, nodes: out.nodes as unknown as Record<string, unknown>, made: out.made, finishedAt: new Date() })
    .where(eq(flowRuns.id, runId));
}

/** A run that broke before it ended: failed, with nothing kept. */
export async function failRun(db: Db, runId: string): Promise<void> {
  await db.update(flowRuns).set({ status: "failed", finishedAt: new Date() }).where(eq(flowRuns.id, runId));
}

/** The settled results written back on the last run, so the canvas shows a job that ended without a new run. */
export async function keepResults(db: Db, runId: string, nodes: NodeResults, status?: RunOutcome["status"]): Promise<void> {
  await db
    .update(flowRuns)
    .set({ nodes: nodes as unknown as Record<string, unknown>, ...(status ? { status } : {}) })
    .where(eq(flowRuns.id, runId));
}

export async function openProposals(db: Db, flowId: string) {
  const rows = await db
    .select({ id: flowProposals.id, agent: flowProposals.agent, message: flowProposals.message, ops: flowProposals.ops, createdAt: flowProposals.createdAt })
    .from(flowProposals)
    .where(and(eq(flowProposals.flowId, flowId), eq(flowProposals.status, "open")))
    .orderBy(flowProposals.createdAt);
  return rows.flatMap((r) => {
    const ops = ProposalOps.safeParse(r.ops);
    return ops.success ? [{ ...r, ops: ops.data }] : [];
  });
}

export async function addProposals(db: Db, flowId: string, memberId: string, proposals: Proposal[]): Promise<string[]> {
  if (!proposals.length) return [];
  const rows = await db
    .insert(flowProposals)
    .values(proposals.map((p) => ({ flowId, agent: p.agent, message: p.message, ops: p.ops as unknown as Record<string, unknown>, createdBy: memberId })))
    .returning({ id: flowProposals.id });
  return rows.map((r) => r.id);
}

/** Mark an open proposal accepted or dropped; null when it is not open on this flow any more. */
export async function decideProposal(db: Db, flowId: string, id: string, status: "accepted" | "dropped", memberId: string) {
  if (!/^[0-9a-f-]{36}$/.test(id)) return null;
  const [row] = await db
    .update(flowProposals)
    .set({ status, decidedBy: memberId, decidedAt: new Date() })
    .where(and(eq(flowProposals.id, id), eq(flowProposals.flowId, flowId), eq(flowProposals.status, "open")))
    .returning({ id: flowProposals.id, ops: flowProposals.ops, agent: flowProposals.agent });
  if (!row) return null;
  const ops = ProposalOps.safeParse(row.ops);
  return ops.success ? { ...row, ops: ops.data } : null;
}
