import { randomUUID } from "node:crypto";
import { EventType, type AGUIEvent } from "@ag-ui/core";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as schema from "@/db/schema";
import { PgNotifier } from "@/lib/agui/notify";
import { resumeAfter, threadStream } from "@/lib/agui/sse";
import { claimSync, ensureThread, eventsAfter, pgThreadStore, snapshotOf } from "@/lib/agui/store";
import { crewOf } from "@/lib/crew/profiles";
import { CrewRuntime, initialCrewInternal, initialCrewState, type CampaignFacts, type CrewInternal, type CrewState } from "@/lib/crew/runtime";
import { pgPublisher, relayDeliveries } from "@/lib/deliveries";
import { EventBus, type HubEvent } from "@/lib/events";

// A thread's event stream on a real PostgreSQL, as two replicas of the app see it: each with its own pool and its own
// LISTEN connection. TEST_DATABASE_URL names a database this test may migrate; without it the file is skipped.

const url = process.env.TEST_DATABASE_URL;

type Frame = { id: number; event: AGUIEvent };

/** Reads an SSE body frame by frame. */
function reader(stream: ReadableStream<Uint8Array>) {
  const r = stream.getReader();
  const dec = new TextDecoder();
  let buf = "";
  const frames: Frame[] = [];
  let done = false;
  void (async () => {
    for (;;) {
      const { value, done: end } = await r.read().catch(() => ({ value: undefined, done: true }));
      if (end) break;
      buf += dec.decode(value, { stream: true });
      let i: number;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i);
        buf = buf.slice(i + 2);
        if (chunk.startsWith(":")) continue;
        const id = Number(/^id: (\d+)$/m.exec(chunk)![1]);
        const data = /^data: (.*)$/m.exec(chunk)![1]!;
        frames.push({ id, event: JSON.parse(data) as AGUIEvent });
      }
    }
    done = true;
  })();
  return {
    frames,
    get done() {
      return done;
    },
    async until(pred: (f: Frame[]) => boolean, ms = 5000) {
      const end = Date.now() + ms;
      while (!pred(frames)) {
        if (Date.now() > end) throw new Error(`timed out with ${frames.length} frames`);
        await new Promise((res) => setTimeout(res, 10));
      }
    },
    cancel: () => r.cancel().catch(() => {}),
  };
}

const text = (messageId: string, delta: string) => [
  { event: { type: EventType.TEXT_MESSAGE_START, messageId, role: "assistant" } as AGUIEvent },
  { event: { type: EventType.TEXT_MESSAGE_CONTENT, messageId, delta } as AGUIEvent },
  { event: { type: EventType.TEXT_MESSAGE_END, messageId } as AGUIEvent },
];

describe.skipIf(!url)("AG-UI thread streams on PostgreSQL", () => {
  let poolA: Pool;
  let poolB: Pool;
  let a: PgNotifier;
  let b: PgNotifier;
  const dbA = () => drizzle(poolA, { schema });
  const dbB = () => drizzle(poolB, { schema });
  const tag = randomUUID().slice(0, 8);
  let spaceId = "";
  let memberId = "";

  async function campaign() {
    const [c] = await dbA().insert(schema.campaigns).values({ spaceId, title: "Spring", sop: "key-visual", createdBy: memberId }).returning({ id: schema.campaigns.id });
    return ensureThread(dbA(), { id: c!.id, spaceId }, () => ({ crew: { status: "idle" }, n: 0 }));
  }

  beforeAll(async () => {
    poolA = new Pool({ connectionString: url, max: 5 });
    poolB = new Pool({ connectionString: url, max: 5 });
    await migrate(drizzle(poolA), { migrationsFolder: "drizzle" });
    const [m] = await dbA().insert(schema.members).values({ hubLogin: `stream-${tag}`, displayName: "Stream test" }).returning({ id: schema.members.id });
    const [s] = await dbA().insert(schema.spaces).values({ slug: `lumen-${tag}`, name: "Lumen", hubProject: "lumen-studio" }).returning({ id: schema.spaces.id });
    memberId = m!.id;
    spaceId = s!.id;
    a = new PgNotifier(url!);
    b = new PgNotifier(url!);
  });

  afterAll(async () => {
    await a?.close();
    await b?.close();
    if (spaceId) {
      await dbA().delete(schema.spaces).where(eq(schema.spaces.id, spaceId));
      await dbA().delete(schema.members).where(eq(schema.members.id, memberId));
    }
    await poolA?.end();
    await poolB?.end();
  });

  it("starts a new client from snapshots, then streams what another replica writes, live", async () => {
    const thread = await campaign();
    const store = pgThreadStore(dbA(), thread.id);
    await store.write((c) => ({ events: text("m1", "hello"), state: { ...c.state, n: 1 }, result: null }));
    const ac = new AbortController();
    // The stream is on replica B; the writes are on replica A. A long poll: only the notifications can wake it.
    const s = reader(threadStream({ db: dbB(), notifier: b, threadId: thread.id, after: null, signal: ac.signal, pollMs: 60_000 }));
    await s.until((f) => f.length >= 2);
    expect(s.frames.map((f) => f.event.type)).toEqual([EventType.STATE_SNAPSHOT, EventType.MESSAGES_SNAPSHOT]);
    expect(s.frames[0]).toMatchObject({ id: 5, event: { snapshot: { crew: { status: "idle" }, n: 1 } } });
    expect(s.frames[1]!.event).toMatchObject({ messages: [{ id: "m1", role: "assistant", content: "hello" }] });

    await store.write((c) => ({ events: text("m2", "again"), state: { ...c.state, n: 2 }, result: null }));
    await s.until((f) => f.length >= 6);
    expect(s.frames.slice(2).map((f) => [f.id, f.event.type])).toEqual([
      [6, EventType.TEXT_MESSAGE_START],
      [7, EventType.TEXT_MESSAGE_CONTENT],
      [8, EventType.TEXT_MESSAGE_END],
      [9, EventType.STATE_DELTA],
    ]);
    expect(s.frames[5]!.event).toMatchObject({ delta: [{ op: "replace", path: "/n", value: 2 }] });
    ac.abort();
    await s.cancel();
  });

  it("keeps reconnecting after a failed retry and listens again once the database is back", async () => {
    const n = new PgNotifier(url!, 20, 40);
    const target = n as unknown as { connectionString: string; client: { processID?: number } | null };
    const heard: string[] = [];
    try {
      await n.subscribe("agui_reconnect_test", (p) => heard.push(p));
      // The database goes away: its backend is killed and the next tries cannot connect.
      target.connectionString = "postgres://nobody@127.0.0.1:1/none";
      const pid = target.client!.processID;
      await poolA.query("select pg_terminate_backend($1)", [pid]);
      await new Promise((res) => setTimeout(res, 150)); // some retries fail meanwhile
      expect(target.client).toBeNull();
      target.connectionString = url!;
      const end = Date.now() + 5000;
      while (!heard.includes("back")) {
        if (Date.now() > end) throw new Error("the notifier never listened again");
        await poolA.query("select pg_notify('agui_reconnect_test', 'back')");
        await new Promise((res) => setTimeout(res, 20));
      }
    } finally {
      await n.close();
    }
  });

  it("resumes after Last-Event-ID with no event twice and none missed", async () => {
    const thread = await campaign();
    const store = pgThreadStore(dbA(), thread.id);
    for (let i = 0; i < 4; i++) await store.write((c) => ({ events: text(`r${i}`, `part ${i}`), state: { ...c.state, n: i }, result: null }));
    const all = await eventsAfter(dbA(), thread.id, 0);
    expect(all.map((e) => e.seq)).toEqual(Array.from({ length: all.length }, (_, i) => i + 1));

    const first = reader(threadStream({ db: dbB(), notifier: b, threadId: thread.id, after: 0, pollMs: 60_000 }));
    await first.until((f) => f.length === all.length);
    const cut = first.frames[6]!.id;
    await first.cancel();

    // The connection drops; the browser reconnects with the last id it saw, while a writer goes on.
    await store.write((c) => ({ events: text("late", "late"), state: { ...c.state, n: 99 }, result: null }));
    const req = new Request("https://app.test/x", { headers: { "last-event-id": String(cut) } });
    expect(resumeAfter(req)).toBe(cut);
    const second = reader(threadStream({ db: dbA(), notifier: a, threadId: thread.id, after: resumeAfter(req), pollMs: 60_000 }));
    const total = (await eventsAfter(dbA(), thread.id, 0)).length;
    await second.until((f) => f.length > 0 && f.at(-1)!.id === total);
    const ids = [...first.frames.slice(0, 7), ...second.frames].map((f) => f.id);
    expect(ids).toEqual(Array.from({ length: total }, (_, i) => i + 1));
    expect(second.frames[0]!.event.type).not.toBe(EventType.STATE_SNAPSHOT);
    await second.cancel();
    expect(resumeAfter(new Request("https://app.test/x?after=3"))).toBe(3);
    expect(resumeAfter(new Request("https://app.test/x"))).toBeNull();
  });

  it("numbers the events of concurrent writers on two replicas without a gap, and keeps them all for audit", async () => {
    const thread = await campaign();
    const stores = [pgThreadStore(dbA(), thread.id), pgThreadStore(dbB(), thread.id)];
    await Promise.all(
      Array.from({ length: 20 }, (_, i) =>
        stores[i % 2]!.write((c) => ({
          events: [{ event: { type: EventType.CUSTOM, name: "evo.test", value: { i } } as AGUIEvent, source: `hub:${i}:1` }],
          state: { ...c.state, n: (c.state.n as number) + 1 },
          result: null,
        })),
      ),
    );
    const rows = await eventsAfter(dbA(), thread.id, 0);
    expect(rows.map((r) => r.seq)).toEqual(Array.from({ length: rows.length }, (_, i) => i + 1));
    // The snapshot, then each write's event and its delta.
    expect(rows).toHaveLength(1 + 20 * 2);
    expect(rows.filter((r) => r.event.type === EventType.CUSTOM).map((r) => (r.event as { value: { i: number } }).value.i).sort((x, y) => x - y)).toEqual(
      Array.from({ length: 20 }, (_, i) => i),
    );
    expect(rows.filter((r) => r.source.startsWith("hub:"))).toHaveLength(20);
    const snap = await snapshotOf(dbB(), thread.id);
    expect(snap).toMatchObject({ seq: rows.length, state: { n: 20 } });
  });

  it("dispatches each task once when two replicas advance the same crew", async () => {
    const [c] = await dbA().insert(schema.campaigns).values({ spaceId, title: "Spring", sop: "key-visual", createdBy: memberId }).returning({ id: schema.campaigns.id });
    const crew = crewOf({ slug: "lumen", name: "Lumen" });
    const thread = await ensureThread(dbA(), { id: c!.id, spaceId }, () => initialCrewState({ id: c!.id, title: "Spring", sop: "key-visual" }, crew), initialCrewInternal);
    const posts: string[] = [];
    let run = 0;
    const hub = async (path: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body ?? "{}"));
      if (path.endsWith("/dlp/inspect")) return Response.json({ mode: "redact", blocked: false, text: body.text, findings: [] });
      if (path.endsWith("/task-runs")) {
        posts.push(body.input.task);
        await new Promise((r) => setTimeout(r, 20));
        run += 1;
        return Response.json({ task_id: 700 + run, run_id: run, attempt: 1, state: "queued" });
      }
      return Response.json({}, { status: 404 });
    };
    const facts: CampaignFacts = { angleTotal: async () => 30, brief: async () => "brief", brain: async () => ({ banned: [], standards: [] }), gates: async () => [] };
    const replica = (d: ReturnType<typeof dbA>) =>
      new CrewRuntime({ store: pgThreadStore<CrewState, CrewInternal>(d, thread.id), hub, project: "lumen-studio", crew, facts });
    const [one, two] = [replica(dbA()), replica(dbB())];
    const started = await Promise.allSettled([one.start(), two.start()]);
    expect(started.filter((r) => r.status === "rejected")).toHaveLength(1);
    await Promise.all([one.advance(), two.advance(), one.advance()]);
    expect(posts).toEqual(["brief"]);
    const snap = await snapshotOf(dbA(), thread.id);
    expect(snap.state).toMatchObject({ crew: { status: "running" }, tasks: { brief: { status: "running", hubRunId: 1 } } });
    expect(snap.messages.length).toBeGreaterThan(0);
  });

  it("hands the turn to read the hub's runs to one replica at a time", async () => {
    const thread = await campaign();
    const claims = await Promise.all([claimSync(dbA(), thread.id, 60_000), claimSync(dbB(), thread.id, 60_000), claimSync(dbA(), thread.id, 60_000)]);
    expect(claims.filter(Boolean)).toHaveLength(1);
  });

  it("stores each hub webhook delivery once and relays it to every replica's bus", async () => {
    const busA = new EventBus();
    const busB = new EventBus();
    const seen: string[] = [];
    busA.subscribe((e) => seen.push(`A:${e.id}`));
    busB.subscribe((e) => seen.push(`B:${e.id}`));
    const offA = await relayDeliveries(dbA(), a, busA);
    const offB = await relayDeliveries(dbB(), b, busB);
    const event: HubEvent = { id: `d-${tag}`, event: "run.state", project: "lumen-studio", created_at: "2026-11-20T10:00:00Z", data: { run_id: 9 } };
    // The hub retries the delivery; the retry reaches the other replica.
    expect(await pgPublisher(dbA()).publish(event)).toBe(true);
    expect(await pgPublisher(dbB()).publish(event)).toBe(false);
    const end = Date.now() + 5000;
    while (seen.length < 2 && Date.now() < end) await new Promise((r) => setTimeout(r, 10));
    await new Promise((r) => setTimeout(r, 100));
    expect(seen.sort()).toEqual([`A:d-${tag}`, `B:d-${tag}`]);
    offA();
    offB();
    await dbA().delete(schema.hubDeliveries).where(eq(schema.hubDeliveries.id, event.id));
  });
});
