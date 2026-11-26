import { EventType, type AGUIEvent, type Message } from "@ag-ui/core";
import { and, asc, eq, gt, lte, sql } from "drizzle-orm";
import type { Db, Tx } from "@/db/client";
import { threadEvents, threads } from "@/db/schema";
import { messagesFrom } from "./messages";
import { THREAD_CHANNEL } from "./notify";
import { diff } from "./patch";

// A thread's event log on Postgres. Every write goes through `write`: under the thread's row lock it numbers the new
// events from `last_seq`, adds a STATE_DELTA when the state changed, stores them and notifies the replicas, all in one
// transaction. The seq is the event's SSE id: a client that reconnects with Last-Event-ID n gets the events after n,
// none twice and none missed.

export type State = Record<string, unknown>;

export interface ThreadRecord<S = State, I = State> {
  id: string;
  seq: number;
  state: S;
  internal: I;
}

export interface Emitted {
  event: AGUIEvent;
  /** `hub:<run>:<seq>` for a translated hub event; `app` (the default) for the runtime's own. */
  source?: string;
}

export interface Change<T, S = State, I = State> {
  events?: Emitted[];
  state?: S;
  internal?: I;
  result: T;
}

/** What the crew runtime needs of a thread: read it, or change it atomically. Postgres in the app, memory in tests. */
export interface ThreadStore<S = State, I = State> {
  read(): Promise<ThreadRecord<S, I>>;
  write<T>(fn: (cur: ThreadRecord<S, I>) => Change<T, S, I>): Promise<T>;
}

export interface StoredEvent {
  seq: number;
  event: AGUIEvent;
  source: string;
}

/** The events a change stores: its own, and the STATE_DELTA from the state before to the state after, placed before
 * the RUN_FINISHED or RUN_ERROR that ends a run, so the run's state changes stay inside the run. */
export function eventsOf(before: unknown, after: unknown, events: Emitted[] = []): Emitted[] {
  const out = [...events];
  if (after !== undefined) {
    const delta = diff(before, after);
    if (delta.length) {
      const ev: Emitted = { event: { type: EventType.STATE_DELTA, delta, timestamp: Date.now() } };
      const end = out.findIndex((e) => e.event.type === EventType.RUN_FINISHED || e.event.type === EventType.RUN_ERROR);
      if (end >= 0) out.splice(end, 0, ev);
      else out.push(ev);
    }
  }
  return out;
}

export function pgThreadStore<S = State, I = State>(db: Db, threadId: string): ThreadStore<S, I> {
  return {
    async read() {
      const [row] = await db.select().from(threads).where(eq(threads.id, threadId));
      if (!row) throw new Error(`no thread ${threadId}`);
      return { id: row.id, seq: row.lastSeq, state: row.state as S, internal: row.internal as I };
    },
    async write<T>(fn: (cur: ThreadRecord<S, I>) => Change<T, S, I>): Promise<T> {
      return db.transaction(async (tx) => {
        const [row] = await tx.select().from(threads).where(eq(threads.id, threadId)).for("update");
        if (!row) throw new Error(`no thread ${threadId}`);
        const cur: ThreadRecord<S, I> = { id: row.id, seq: row.lastSeq, state: structuredClone(row.state) as S, internal: structuredClone(row.internal) as I };
        const change = fn(cur);
        const events = eventsOf(row.state, change.state, change.events);
        await appendIn(tx, threadId, row.lastSeq, events, change.state, change.internal);
        return change.result;
      });
    },
  };
}

async function appendIn(tx: Tx, threadId: string, lastSeq: number, events: Emitted[], state?: unknown, internal?: unknown) {
  let seq = lastSeq;
  if (events.length) {
    const rows = events.map((e) => ({ threadId, seq: ++seq, type: e.event.type, event: e.event as unknown as Record<string, unknown>, source: e.source ?? "app" }));
    for (let i = 0; i < rows.length; i += 500) await tx.insert(threadEvents).values(rows.slice(i, i + 500));
  }
  const set: Partial<typeof threads.$inferInsert> = { lastSeq: seq };
  if (state !== undefined) set.state = state as Record<string, unknown>;
  if (internal !== undefined) set.internal = internal as Record<string, unknown>;
  if (events.length || state !== undefined || internal !== undefined) await tx.update(threads).set(set).where(eq(threads.id, threadId));
  if (events.length) await tx.execute(sql`select pg_notify(${THREAD_CHANNEL}, ${`${threadId}:${seq}`})`);
}

/** The campaign's thread, made the first time with a STATE_SNAPSHOT of `initial` as its first event. */
export async function ensureThread(
  db: Db,
  campaign: { id: string; spaceId: string },
  initial: () => State,
  initialInternal: () => State = () => ({}),
): Promise<{ id: string; created: boolean }> {
  const [found] = await db.select({ id: threads.id }).from(threads).where(eq(threads.campaignId, campaign.id));
  if (found) return { id: found.id, created: false };
  return db.transaction(async (tx) => {
    const state = initial();
    const [row] = await tx
      .insert(threads)
      .values({ campaignId: campaign.id, spaceId: campaign.spaceId, state, internal: initialInternal() })
      .onConflictDoNothing({ target: threads.campaignId })
      .returning({ id: threads.id });
    if (!row) {
      const [other] = await tx.select({ id: threads.id }).from(threads).where(eq(threads.campaignId, campaign.id));
      return { id: other!.id, created: false };
    }
    await appendIn(tx, row.id, 0, [{ event: { type: EventType.STATE_SNAPSHOT, snapshot: state, timestamp: Date.now() } }]);
    return { id: row.id, created: true };
  });
}

export async function threadOf(db: Db, campaignId: string) {
  const [row] = await db.select().from(threads).where(eq(threads.campaignId, campaignId));
  return row ?? null;
}

/** The stored events after `after`, in seq order. */
export async function eventsAfter(db: Db, threadId: string, after: number, limit = 500): Promise<StoredEvent[]> {
  const rows = await db
    .select({ seq: threadEvents.seq, event: threadEvents.event, source: threadEvents.source })
    .from(threadEvents)
    .where(and(eq(threadEvents.threadId, threadId), gt(threadEvents.seq, after)))
    .orderBy(asc(threadEvents.seq))
    .limit(limit);
  return rows.map((r) => ({ seq: r.seq, event: r.event as unknown as AGUIEvent, source: r.source }));
}

/** What a client that has nothing yet starts from: the state and the messages as of `seq`, read together. */
export async function snapshotOf(db: Db, threadId: string): Promise<{ seq: number; state: State; messages: Message[] }> {
  return db.transaction(
    async (tx) => {
      const [row] = await tx.select({ seq: threads.lastSeq, state: threads.state }).from(threads).where(eq(threads.id, threadId));
      if (!row) throw new Error(`no thread ${threadId}`);
      const rows = await tx
        .select({ event: threadEvents.event })
        .from(threadEvents)
        .where(and(eq(threadEvents.threadId, threadId), lte(threadEvents.seq, row.seq)))
        .orderBy(asc(threadEvents.seq));
      return { seq: row.seq, state: row.state, messages: messagesFrom(rows.map((r) => r.event as unknown as AGUIEvent)) };
    },
    { isolationLevel: "repeatable read", accessMode: "read only" },
  );
}

/** Claim the thread's turn to read the hub's runs: true for one caller at a time, at most once per `everyMs`. */
export async function claimSync(db: Db, threadId: string, everyMs = 2000): Promise<boolean> {
  const rows = await db
    .update(threads)
    .set({ syncedAt: sql`now()` })
    .where(and(eq(threads.id, threadId), sql`(${threads.syncedAt} is null or ${threads.syncedAt} < now() - make_interval(secs => ${everyMs / 1000}))`))
    .returning({ id: threads.id });
  return rows.length > 0;
}
