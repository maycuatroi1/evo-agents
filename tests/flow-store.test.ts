import { randomUUID } from "node:crypto";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as schema from "@/db/schema";
import { emptyGraph, FlowError } from "@/lib/flow/graph";
import type { NodeResults, RunOutcome } from "@/lib/flow/run";
import { RUN_TIMEOUT_MS, failRun, finishRun, lastResults, startRun, type FlowRow } from "@/lib/flow/store";

// The run history on PostgreSQL: a run that broke or is still going never hides the results the next run keeps, and
// one flow runs one at a time.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

const made = (id: string): NodeResults => ({ [id]: { hash: `h-${id}`, status: "done", costUsd: 0.04, estimateUsd: 0.04, at: "2026-11-20T09:00:00Z" } });
const outcome = (nodes: NodeResults): RunOutcome => ({ nodes, status: "done", costUsd: 0.04, estimateUsd: 0.04, made: Object.keys(nodes) });

describe.skipIf(!admin)("flow runs, on PostgreSQL", () => {
  let adminPool: Pool;
  let pool: Pool;
  const db = () => drizzle(pool, { schema });
  let flow: FlowRow;
  let member = "";

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: "lead", displayName: "lead" }).returning({ id: schema.members.id });
    const [sp] = await db().insert(schema.spaces).values({ slug: "lumen-studio", name: "Lumen Studio", hubProject: "lumen-hub" }).returning({ id: schema.spaces.id });
    const [c] = await db().insert(schema.campaigns).values({ spaceId: sp!.id, title: "Summer", sop: "key-visual", createdBy: m!.id }).returning({ id: schema.campaigns.id });
    member = m!.id;
    [flow] = (await db().insert(schema.flows).values({ campaignId: c!.id, spaceId: sp!.id, graph: emptyGraph() as never, createdBy: member }).returning()) as [FlowRow];
  });

  afterAll(async () => {
    await pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  it("keeps the last finished results through a run still going and a run that broke", async () => {
    const one = await startRun(db(), flow, member);
    await finishRun(db(), one, outcome(made("a")));
    expect(await lastResults(db(), flow.id)).toEqual({ runId: one, nodes: made("a") });

    const two = await startRun(db(), flow, member);
    // Still going: it holds no results yet, so the canvas and the next run read the finished one.
    expect((await lastResults(db(), flow.id)).runId).toBe(one);
    await failRun(db(), two, (await lastResults(db(), flow.id)).nodes);
    expect(await lastResults(db(), flow.id)).toEqual({ runId: two, nodes: made("a") });
  });

  it("refuses a second run while one is going, and not once that one is past the timeout", async () => {
    const going = await startRun(db(), flow, member);
    const second = await startRun(db(), flow, member).catch((e: unknown) => e);
    expect(second).toBeInstanceOf(FlowError);
    expect((second as FlowError).status).toBe(409);
    // Two at once: only one starts.
    await finishRun(db(), going, outcome(made("b")));
    const both = await Promise.allSettled([startRun(db(), flow, member), startRun(db(), flow, member)]);
    expect(both.map((r) => r.status).sort()).toEqual(["fulfilled", "rejected"]);
    // A run that never finished (its process died) blocks no other once the timeout has passed.
    const later = new Date(Date.now() + RUN_TIMEOUT_MS + 60_000);
    expect(typeof (await startRun(db(), flow, member, later))).toBe("string");
  });
});
