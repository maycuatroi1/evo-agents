import { and, desc, eq, gt, inArray, isNotNull } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, curatorCycles, deliverableVersions, reviewHistory, reviewPins } from "@/db/schema";
import type { HubCall } from "../dlp";
import { parseVerdict, type Replay, type Signal, type TestItem } from "./loop";

/** The largest test set a replay sends: the most recent returned deliverables. */
export const TEST_SET_MAX = 40;

/** When the space's last approved cycle was decided: a new capture takes what came after it. */
export async function lastApprovedAt(db: Db, spaceId: string): Promise<Date | null> {
  const [row] = await db
    .select({ at: curatorCycles.decidedAt })
    .from(curatorCycles)
    .where(and(eq(curatorCycles.spaceId, spaceId), eq(curatorCycles.status, "approved")))
    .orderBy(desc(curatorCycles.decidedAt))
    .limit(1);
  return row?.at ?? null;
}

/** Step 1: the review pins and the reasons of returned sign-offs of the space's campaigns since `since`. */
export async function captureSignals(db: Db, spaceId: string, since: Date | null): Promise<Signal[]> {
  const pins = await db
    .select({ id: reviewPins.id, campaignId: deliverableVersions.campaignId, versionId: reviewPins.versionId, text: reviewPins.body })
    .from(reviewPins)
    .innerJoin(deliverableVersions, eq(deliverableVersions.id, reviewPins.versionId))
    .innerJoin(campaigns, eq(campaigns.id, deliverableVersions.campaignId))
    .where(and(eq(campaigns.spaceId, spaceId), since ? gt(reviewPins.createdAt, since) : undefined));
  const returns = await db
    .select({ id: reviewHistory.id, campaignId: reviewHistory.campaignId, versionId: reviewHistory.versionId, text: reviewHistory.note })
    .from(reviewHistory)
    .innerJoin(campaigns, eq(campaigns.id, reviewHistory.campaignId))
    .where(
      and(
        eq(campaigns.spaceId, spaceId),
        eq(reviewHistory.decision, "changes_requested"),
        isNotNull(reviewHistory.note),
        since ? gt(reviewHistory.createdAt, since) : undefined,
      ),
    );
  return [
    ...pins.map((p) => ({ source: "pin" as const, ...p })),
    ...returns.map((r) => ({ source: "return" as const, ...r, text: r.text ?? "" })),
  ].filter((s) => s.text.trim() !== "");
}

/** The deliverables the notes were made on, with their text: what the replay judges both arms against. */
export async function testSetOf(db: Db, signals: Signal[], ids: string[]): Promise<TestItem[]> {
  const versionIds = [...new Set(signals.filter((s) => ids.includes(s.id) && s.versionId).map((s) => s.versionId!))];
  if (versionIds.length === 0) return [];
  const rows = await db
    .select({ id: deliverableVersions.id, body: deliverableVersions.body, note: deliverableVersions.note })
    .from(deliverableVersions)
    .where(inArray(deliverableVersions.id, versionIds))
    .orderBy(desc(deliverableVersions.createdAt))
    .limit(TEST_SET_MAX);
  return rows
    .map((r) => ({ versionId: r.id, text: [r.body, r.note].filter(Boolean).join("\n") }))
    .filter((t) => t.text.trim() !== "");
}

/** A hub replay's state, read again from its task run; a sandbox replay or a reported verdict stays as it is. */
export async function refreshReplay(hub: HubCall, project: string, replay: Replay): Promise<Replay> {
  if (replay.mode !== "hub" || replay.verdict) return replay;
  const res = await hub(`/v1/projects/${encodeURIComponent(project)}/task-runs/${replay.taskId}`, { method: "GET" });
  if (!res.ok) return replay;
  const run = (await res.json()) as { state?: string; output?: string | null };
  return { ...replay, state: run.state ?? replay.state, verdict: parseVerdict(run.output) };
}
