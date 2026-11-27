import { randomUUID } from "node:crypto";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import { ensureThread } from "@/lib/agui/store";
import { driveOnce, forgetDriver, rememberDriver, type FollowCrew } from "@/lib/crew/driver";
import { streamWhileVisible } from "@/components/ui/visibleStream";

const url = process.env.TEST_DATABASE_URL;
const KEY = "k".repeat(48);

describe.skipIf(!url)("the crew driver on PostgreSQL", () => {
  let pool: Pool;
  const db = () => drizzle(pool, { schema });
  const tag = randomUUID().slice(0, 8);
  let spaceId = "";
  let memberId = "";

  async function thread(status: string) {
    const [c] = await db().insert(schema.campaigns).values({ spaceId, title: `Spring ${status}`, sop: "key-visual", createdBy: memberId }).returning({ id: schema.campaigns.id });
    return ensureThread(db(), { id: c!.id, spaceId }, () => ({ crew: { status } }));
  }

  beforeAll(async () => {
    pool = new Pool({ connectionString: url, max: 3 });
    await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: `driver-${tag}`, displayName: "Driver test" }).returning({ id: schema.members.id });
    const [s] = await db().insert(schema.spaces).values({ slug: `northwind-${tag}`, name: "Northwind", hubProject: "northwind-studio" }).returning({ id: schema.spaces.id });
    memberId = m!.id;
    spaceId = s!.id;
  });

  afterAll(async () => {
    if (spaceId) {
      await db().delete(schema.spaces).where(eq(schema.spaces.id, spaceId));
      await db().delete(schema.members).where(eq(schema.members.id, memberId));
    }
    await pool?.end();
  });

  it("follows a running crew as whoever started it, sealed at rest, and leaves the others alone", async () => {
    const soon = new Date(Date.now() + 3600_000).toISOString();
    const running = await thread("running");
    const waiting = await thread("waiting");
    const ended = await thread("running");
    const session = { token: `evs_${tag}`, login: `driver-${tag}`, expiresAt: soon };
    await rememberDriver(db(), running.id, session, KEY);
    await rememberDriver(db(), waiting.id, session, KEY);
    await rememberDriver(db(), ended.id, { ...session, expiresAt: new Date(Date.now() - 1000).toISOString() }, KEY);

    const [row] = await db().select({ driver: schema.threads.driver }).from(schema.threads).where(eq(schema.threads.id, running.id));
    expect(JSON.stringify(row!.driver)).not.toContain(session.token);

    const seen: { thread: string; token: string; project: string | null }[] = [];
    const run: FollowCrew = async (_db, threadId, campaign, token) => {
      seen.push({ thread: threadId, token, project: campaign.hubProject });
    };
    await driveOnce(db(), KEY, run);
    const mine = seen.filter((s) => [running.id, waiting.id, ended.id].includes(s.thread));
    expect(mine).toEqual([{ thread: running.id, token: session.token, project: "northwind-studio" }]);

    // Another key opens nothing; a stopped crew forgets its driver.
    seen.length = 0;
    await driveOnce(db(), "x".repeat(48), run);
    expect(seen.filter((s) => s.thread === running.id)).toEqual([]);
    await forgetDriver(db(), running.id);
    await driveOnce(db(), KEY, run);
    expect(seen.filter((s) => s.thread === running.id)).toEqual([]);
  });

  it("logs a thread that fails without its token and goes on with the next", async () => {
    const soon = new Date(Date.now() + 3600_000).toISOString();
    const a = await thread("running");
    const b = await thread("running");
    await rememberDriver(db(), a.id, { token: `evs_bad_${tag}`, login: "x", expiresAt: soon }, KEY);
    await rememberDriver(db(), b.id, { token: `evs_good_${tag}`, login: "x", expiresAt: soon }, KEY);
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    const done: string[] = [];
    await driveOnce(db(), KEY, async (_db, threadId, _c, token) => {
      if (token.includes("bad")) throw new Error("hub said 502");
      done.push(threadId);
    });
    expect(done).toContain(b.id);
    const logged = errors.mock.calls.map((c) => String(c[0])).join("\n");
    expect(logged).toContain("hub said 502");
    expect(logged).not.toContain(`evs_bad_${tag}`);
    errors.mockRestore();
    await forgetDriver(db(), a.id);
    await forgetDriver(db(), b.id);
  });
});

describe("streamWhileVisible", () => {
  const listeners: (() => void)[] = [];
  const doc = { visibilityState: "visible" as "visible" | "hidden", addEventListener: (_: string, f: () => void) => listeners.push(f), removeEventListener: () => listeners.splice(0) };
  const fire = (v: "visible" | "hidden") => {
    doc.visibilityState = v;
    listeners.forEach((f) => f());
  };

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    listeners.splice(0);
  });

  it("lets go of the stream in a hidden tab after the grace and opens a new one when shown", () => {
    vi.useFakeTimers();
    vi.stubGlobal("document", doc);
    doc.visibilityState = "visible";
    const opened: { closed: boolean }[] = [];
    const open = () => {
      const s = { closed: false, close() { this.closed = true; } };
      opened.push(s);
      return s as unknown as EventSource;
    };
    const reopened = vi.fn();
    const stop = streamWhileVisible(open, { graceMs: 1000, onReopen: reopened });
    expect(opened).toHaveLength(1);

    // A short trip away keeps the stream.
    fire("hidden");
    vi.advanceTimersByTime(500);
    fire("visible");
    vi.advanceTimersByTime(1000);
    expect(opened[0]!.closed).toBe(false);
    expect(opened).toHaveLength(1);

    fire("hidden");
    vi.advanceTimersByTime(1000);
    expect(opened[0]!.closed).toBe(true);
    fire("visible");
    expect(opened).toHaveLength(2);
    expect(reopened).toHaveBeenCalledTimes(1);

    stop();
    expect(opened[1]!.closed).toBe(true);
  });
});
