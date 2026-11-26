import type { AGUIEvent } from "@ag-ui/core";
import { and, asc, desc, eq, gt, inArray, isNotNull, sql } from "drizzle-orm";
import type { Db } from "@/db/client";
import { campaigns, curatorCycles, deliverableVersions, reviewHistory, reviewPins, threadEvents, threads } from "@/db/schema";
import type { HubCall } from "../dlp";
import { agentOfNote, KEPT_DAYS, threadSignals, type HistoryThread } from "./history";
import { parseVerdict, type ReadStats, type Replay, type Signal, type TestItem } from "./loop";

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

/** The threads the Curator reads at most in one cycle: the latest. */
export const THREADS_MAX = 200;

/** The space's campaign threads with the events the Curator reads (src/lib/curator/history.ts): the app's own tool
 * calls, the steps, the ends of runs and the people's messages, never the agents' streamed text. */
export async function historyThreads(db: Db, spaceId: string): Promise<HistoryThread[]> {
  const rows = await db
    .select({ id: threads.id, campaignId: threads.campaignId, state: threads.state, internal: threads.internal })
    .from(threads)
    .where(eq(threads.spaceId, spaceId))
    .orderBy(desc(threads.createdAt))
    .limit(THREADS_MAX);
  if (rows.length === 0) return [];
  const events = await db
    .select({ threadId: threadEvents.threadId, seq: threadEvents.seq, event: threadEvents.event, createdAt: threadEvents.createdAt })
    .from(threadEvents)
    .where(
      and(
        inArray(
          threadEvents.threadId,
          rows.map((r) => r.id),
        ),
        sql`(${threadEvents.type} in ('STEP_STARTED', 'RUN_FINISHED', 'TEXT_MESSAGE_START')
          or (${threadEvents.type} like 'TOOL_CALL_%' and ${threadEvents.event}->>'toolCallId' like 'app-%')
          or (${threadEvents.type} = 'TEXT_MESSAGE_CONTENT' and ${threadEvents.event}->>'messageId' ~ '^hub-run-[0-9]+-u[0-9]+$'))`,
      ),
    )
    .orderBy(asc(threadEvents.threadId), asc(threadEvents.seq));
  const byThread = new Map<string, HistoryThread["events"]>();
  for (const e of events) {
    const ev = e.event as unknown as AGUIEvent;
    const at = typeof ev.timestamp === "number" ? ev.timestamp : e.createdAt.getTime();
    byThread.set(e.threadId, [...(byThread.get(e.threadId) ?? []), { seq: e.seq, event: ev, at }]);
  }
  return rows.map((r) => ({
    id: r.id,
    campaignId: r.campaignId,
    state: r.state as HistoryThread["state"],
    internal: r.internal as HistoryThread["internal"],
    events: byThread.get(r.id) ?? [],
  }));
}

export async function readStats(db: Db, spaceId: string, since: Date | null, now = new Date()): Promise<ReadStats> {
  const [row] = await db
    .select({
      threads: sql<number>`count(distinct ${threadEvents.threadId})::int`,
      messages: sql<number>`count(*) filter (where ${threadEvents.type} = 'TEXT_MESSAGE_START')::int`,
      first: sql<string | null>`min(${threadEvents.createdAt})`,
    })
    .from(threadEvents)
    .innerJoin(threads, eq(threads.id, threadEvents.threadId))
    .where(and(eq(threads.spaceId, spaceId), since ? gt(threadEvents.createdAt, since) : undefined));
  const first = row?.first ? new Date(row.first).toISOString() : null;
  return { threads: row?.threads ?? 0, messages: row?.messages ?? 0, from: since?.toISOString() ?? first, to: now.toISOString() };
}

/** The start of the "kept as is" window. */
export const keptSince = (now: number) => now - KEPT_DAYS * 86_400_000;

/** Step 1: the review pins and the reasons of returned sign-offs of the space's campaigns since `since`, then the
 * notes of the crew's thread history since then. */
export async function captureSignals(db: Db, spaceId: string, since: Date | null, history?: HistoryThread[]): Promise<Signal[]> {
  const pins = await db
    .select({
      id: reviewPins.id,
      campaignId: deliverableVersions.campaignId,
      versionId: reviewPins.versionId,
      text: reviewPins.body,
      format: deliverableVersions.format,
      body: deliverableVersions.body,
      threadId: threads.id,
      createdAt: reviewPins.createdAt,
    })
    .from(reviewPins)
    .innerJoin(deliverableVersions, eq(deliverableVersions.id, reviewPins.versionId))
    .innerJoin(campaigns, eq(campaigns.id, deliverableVersions.campaignId))
    .leftJoin(threads, eq(threads.campaignId, campaigns.id))
    .where(and(eq(campaigns.spaceId, spaceId), since ? gt(reviewPins.createdAt, since) : undefined));
  const returns = await db
    .select({
      id: reviewHistory.id,
      campaignId: reviewHistory.campaignId,
      versionId: reviewHistory.versionId,
      text: reviewHistory.note,
      format: deliverableVersions.format,
      body: deliverableVersions.body,
      threadId: threads.id,
      createdAt: reviewHistory.createdAt,
    })
    .from(reviewHistory)
    .innerJoin(campaigns, eq(campaigns.id, reviewHistory.campaignId))
    .leftJoin(deliverableVersions, eq(deliverableVersions.id, reviewHistory.versionId))
    .leftJoin(threads, eq(threads.campaignId, campaigns.id))
    .where(
      and(
        eq(campaigns.spaceId, spaceId),
        eq(reviewHistory.decision, "changes_requested"),
        isNotNull(reviewHistory.note),
        since ? gt(reviewHistory.createdAt, since) : undefined,
      ),
    );
  const note = (source: "pin" | "return", r: (typeof pins)[number] | (typeof returns)[number]): Signal => {
    const s: Signal = { source, id: r.id, campaignId: r.campaignId, versionId: r.versionId, text: r.text ?? "", threadId: r.threadId, at: r.createdAt.getTime() };
    return { ...s, agent: agentOfNote(s, r.format, r.body) };
  };
  const ms = since?.getTime() ?? null;
  return [
    ...pins.map((p) => note("pin", p)),
    ...returns.map((r) => note("return", r)),
    ...(history ?? (await historyThreads(db, spaceId))).flatMap((t) => threadSignals(t, ms)),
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
