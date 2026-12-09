import { and, asc, desc, eq, inArray, notLike } from "drizzle-orm";
import type { Db } from "@/db/client";
import { atLeast, type Role } from "@/db/access";
import { campaigns, creativeSteps, deliverableVersions, members, reviewHistory, spaceMembers, spaces, threads } from "@/db/schema";
import { resolveConfig } from "../review/config";
import { canSignNow, signoffState, type Signature } from "../review/signoff";
import { PASS_MARK } from "../create/flow";
import type { AgentId } from "../design/agents";
import { agentOfRole, stepNumber, type ThreadState } from "./timeline";
import { deskOf } from "./desk-state";
import { noticesFor } from "../knowledge/store";
import type { Notice } from "../knowledge/lifecycle";

// Home and the thread list read every campaign of the person's spaces as a thread: what waits for them, what the crew
// is doing, and the latest versions. One query per table, whatever the number of campaigns.

export type WaitReason = "angle_gate" | "dlp_block" | "confirm_spend" | "approval" | "signoff";

export interface InboxThread {
  id: string;
  title: string;
  space: string;
  spaceName: string;
  role: Role;
  status: string;
  crew: string | null;
  waiting: WaitReason[];
  /** Done tasks over planned ones, while the crew has a plan. */
  progress: number | null;
  /** The agent working now, or the one that waits for the person. */
  agent: AgentId | null;
  /** What that agent does, as the plan names it. */
  line: string | null;
}

export interface CrewNow {
  agent: AgentId;
  task: string;
  thread: string;
  title: string;
}

export interface RecentArtifact {
  id: string;
  campaign: string;
  title: string;
  format: string;
  version: number;
  excerpt: string;
}

/** Whether this person may sign the level a campaign in review waits on, by its chain and the signatures of its last
 * round. With no signature yet, the chain's first level. */
export function signsNext(chainConfig: { space: unknown; campaign: unknown }, signatures: Signature[], me: { id: string; role: Role }): boolean {
  const { chain } = resolveConfig(chainConfig.space, chainConfig.campaign);
  const round = signatures.reduce((m, s) => Math.max(m, s.round), 0);
  const last = signatures.filter((s) => s.round === round);
  return canSignNow(signoffState(last, last[0]?.heads ?? [], chain), me);
}

/** What a thread waits for from this person: the crew's interrupts, an angle under the mark, the next signature. A
 * campaign in review waits on this person's signature when `mySignature` says so; without it, on any signer's. */
export function waitingFor(t: { state: ThreadState | null; angle: number | null; status: string; role: Role; mySignature?: boolean }): WaitReason[] {
  const out = new Set<WaitReason>();
  for (const i of t.state?.interrupts ?? []) if (i.reason === "angle_gate" || i.reason === "dlp_block" || i.reason === "confirm_spend" || i.reason === "approval") out.add(i.reason);
  const step = deskOf(t.state).step;
  if (step && stepNumber(step) >= stepNumber("angle") && (t.angle === null || t.angle < PASS_MARK)) out.add("angle_gate");
  if (t.status === "in_review" && (t.mySignature ?? atLeast(t.role, "team_lead"))) out.add("signoff");
  return [...out];
}

export function threadOfRow(row: { id: string; title: string; space: string; spaceName: string; role: Role; status: string; state: ThreadState | null; angle: number | null; mySignature?: boolean }): InboxThread {
  const tasks = Object.values(row.state?.tasks ?? {}).filter((t) => t !== undefined);
  const busy = tasks.find((t) => t.status === "running" || t.status === "dispatching");
  const blocked = tasks.find((t) => t.status === "blocked");
  const waiting = waitingFor(row);
  const focus = busy ?? blocked;
  return {
    id: row.id,
    title: row.title,
    space: row.space,
    spaceName: row.spaceName,
    role: row.role,
    status: row.status,
    crew: row.state?.crew?.status ?? null,
    waiting,
    progress: tasks.length ? tasks.filter((t) => t.status === "done").length / tasks.length : null,
    agent: focus ? agentOfRole(focus.role) : waiting.includes("signoff") || waiting.includes("approval") ? "producer" : null,
    line: focus?.title ?? null,
  };
}

export async function inboxOf(db: Db, login: string): Promise<{ threads: InboxThread[]; crew: CrewNow[]; recent: RecentArtifact[]; expiring: Notice[] }> {
  const rows = await db
    .select({
      id: campaigns.id,
      title: campaigns.title,
      status: campaigns.status,
      space: spaces.slug,
      spaceName: spaces.name,
      role: spaceMembers.role,
      state: threads.state,
      me: members.id,
      spaceConfig: spaces.reviewConfig,
      campaignConfig: campaigns.reviewConfig,
    })
    .from(campaigns)
    .innerJoin(spaces, eq(spaces.id, campaigns.spaceId))
    .innerJoin(spaceMembers, eq(spaceMembers.spaceId, spaces.id))
    .innerJoin(members, and(eq(members.id, spaceMembers.memberId), eq(members.hubLogin, login)))
    .leftJoin(threads, eq(threads.campaignId, campaigns.id))
    .orderBy(desc(campaigns.createdAt))
    .limit(100);
  const ids = rows.map((r) => r.id);
  const angles = ids.length
    ? await db
        .select({ id: creativeSteps.campaignId, score: creativeSteps.score })
        .from(creativeSteps)
        .where(and(inArray(creativeSteps.campaignId, ids), eq(creativeSteps.step, "angle")))
    : [];
  const inReview = rows.filter((r) => r.status === "in_review").map((r) => r.id);
  const history = inReview.length
    ? await db
        .select({ campaignId: reviewHistory.campaignId, round: reviewHistory.round, tier: reviewHistory.tier, decision: reviewHistory.decision, actorId: reviewHistory.actorId, heads: reviewHistory.heads, final: reviewHistory.final })
        .from(reviewHistory)
        .where(inArray(reviewHistory.campaignId, inReview))
        .orderBy(asc(reviewHistory.createdAt))
    : [];
  const list = rows.map((r) =>
    threadOfRow({
      ...r,
      state: (r.state as ThreadState | null) ?? null,
      angle: angles.find((a) => a.id === r.id)?.score ?? null,
      mySignature:
        r.status === "in_review"
          ? signsNext(
              { space: r.spaceConfig, campaign: r.campaignConfig },
              history.filter((h) => h.campaignId === r.id).map((h) => ({ round: h.round, tier: h.tier, decision: h.decision as Signature["decision"], actorId: h.actorId, heads: h.heads ?? [], final: h.final })),
              { id: r.me, role: r.role },
            )
          : false,
    }),
  );
  const crew: CrewNow[] = [];
  for (const r of rows) {
    for (const t of Object.values((r.state as ThreadState | null)?.tasks ?? {})) {
      if (t && (t.status === "running" || t.status === "dispatching")) crew.push({ agent: agentOfRole(t.role), task: t.title, thread: r.id, title: r.title });
    }
  }
  const versions = ids.length
    ? await db
        .select({
          id: deliverableVersions.id,
          campaign: deliverableVersions.campaignId,
          format: deliverableVersions.format,
          version: deliverableVersions.version,
          body: deliverableVersions.body,
        })
        .from(deliverableVersions)
        .where(and(inArray(deliverableVersions.campaignId, ids), eq(deliverableVersions.reverted, false), notLike(deliverableVersions.format, "doc:%")))
        .orderBy(desc(deliverableVersions.createdAt))
        .limit(6)
    : [];
  const recent = versions.map((v) => ({
    id: v.id,
    campaign: v.campaign,
    title: rows.find((r) => r.id === v.campaign)?.title ?? "",
    format: v.format,
    version: v.version,
    excerpt: (v.body ?? "").slice(0, 140),
  }));
  // Knowledge and asset usage rights of the person's spaces that run out within 30 days.
  const mine = await db
    .select({ id: spaceMembers.spaceId })
    .from(spaceMembers)
    .innerJoin(members, and(eq(members.id, spaceMembers.memberId), eq(members.hubLogin, login)));
  const expiring = (await noticesFor(db, mine.map((m) => m.id))).slice(0, 20);
  return { threads: list, crew: crew.slice(0, 6), recent, expiring };
}
