import { randomUUID } from "node:crypto";
import { and, eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import * as schema from "@/db/schema";
import type { BrandRule } from "@/lib/rules/model";
import { imageVerdicts, recordHits, type ImageAsk, type ImageReader } from "@/lib/rules/store";

// The kept image verdicts of the brand rules, on a real PostgreSQL for its unique index: a review hit and an image
// verdict of the same rule and version are two rows; a check still running is read again, not asked again; a run that
// ends without a verdict is asked again. Set TEST_DATABASE_URL to a server this test may create a scratch database on;
// without it the file is skipped.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `brand_images_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("image verdicts on PostgreSQL", () => {
  let adminPool: Pool;
  let pool: Pool;
  const ids = { space: "", member: "", campaign: "", version: "", rule: "" };
  const db = () => drizzle(pool, { schema });
  const rule = (): BrandRule => ({
    id: ids.rule,
    kind: "lock",
    subtype: "logo",
    title: "Northwind logo",
    text: "Only the master logo file",
    scope: ["all"],
    onViolation: "block",
    status: "active",
    checks: [
      { kind: "phrases_absent", label: "No claim", phrases: ["best bank"] },
      { kind: "image", label: "Master logo", question: "Is the logo the master file, unchanged?" },
    ],
    assetIds: [],
  });
  const target = () => ({ id: ids.version, campaignId: ids.campaign, format: "kv", body: "best bank in town", note: null, assetId: "asset" });

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(pool), { migrationsFolder: "drizzle" });
    const [m] = await db().insert(schema.members).values({ hubLogin: "designer", displayName: "Designer" }).returning();
    const [s] = await db().insert(schema.spaces).values({ slug: "northwind", name: "Northwind" }).returning();
    const [a] = await db().insert(schema.assets).values({ spaceId: s!.id, objectKey: "northwind/kv-1.png", name: "kv-1.png", contentType: "image/png", status: "ready", createdBy: m!.id }).returning();
    const [c] = await db().insert(schema.campaigns).values({ spaceId: s!.id, title: "Lumen launch", sop: "standard", createdBy: m!.id }).returning();
    const [v] = await db().insert(schema.deliverableVersions).values({ campaignId: c!.id, version: 1, format: "kv", assetId: a!.id, body: "best bank in town", createdBy: m!.id }).returning();
    const [r] = await db().insert(schema.brandRules).values({ spaceId: s!.id, kind: "lock", subtype: "logo", title: "Northwind logo", text: "x", status: "active", createdBy: m!.id }).returning();
    Object.assign(ids, { space: s!.id, member: m!.id, campaign: c!.id, version: v!.id, rule: r!.id });
  });

  afterAll(async () => {
    await pool?.end();
    await adminPool?.query(`DROP DATABASE IF EXISTS ${scratch}`);
    await adminPool?.end();
  });

  const rows = (source: "review" | "image") =>
    db().select().from(schema.brandRuleHits).where(and(eq(schema.brandRuleHits.ruleId, ids.rule), eq(schema.brandRuleHits.source, source)));

  it("keeps a review hit and the image check of the same rule and version apart, and asks the check once while it runs", async () => {
    let asked = 0;
    let answer: Awaited<ReturnType<ImageReader>> = { state: "running" };
    const ask: ImageAsk = {
      check: async () => ({ callId: null, taskId: `task-${++asked}`, detail: null }),
      read: async () => answer,
    };
    await recordHits(db(), [{ ruleId: ids.rule, versionId: ids.version, campaignId: ids.campaign, outcome: "block", detail: '"best bank" x1' }]);

    // Never asked: the review hit is not read as the image verdict, so the check is asked.
    expect(await imageVerdicts(db(), [rule()], [target()], ask)).toMatchObject([{ outcome: "unchecked" }]);
    expect(asked).toBe(1);
    expect(await rows("review")).toMatchObject([{ outcome: "block", taskId: null }]);
    expect(await rows("image")).toMatchObject([{ outcome: "unchecked", taskId: "task-1" }]);

    // Still running: read again, not asked again; a view reads the kept row and asks nothing.
    expect(await imageVerdicts(db(), [rule()], [target()], ask)).toMatchObject([{ outcome: "unchecked" }]);
    expect(await imageVerdicts(db(), [rule()], [target()])).toMatchObject([{ outcome: "unchecked" }]);
    expect(asked).toBe(1);

    // Brand Guardian answered FAIL: the verdict is kept and the review hit is untouched.
    answer = { state: "done", text: "FAIL: the logo was redrawn" };
    expect(await imageVerdicts(db(), [rule()], [target()], ask)).toMatchObject([{ outcome: "block", detail: "FAIL: the logo was redrawn" }]);
    expect(await rows("image")).toMatchObject([{ outcome: "block", taskId: "task-1" }]);
    expect(await rows("review")).toMatchObject([{ outcome: "block", detail: '"best bank" x1' }]);
    expect(asked).toBe(1);
  });

  it("asks again a check whose run ended without a verdict, and keeps nothing that passed without a model", async () => {
    await db().update(schema.brandRuleHits).set({ outcome: "unchecked", taskId: "task-old" }).where(eq(schema.brandRuleHits.source, "image"));
    let asked = 0;
    const ask: ImageAsk = {
      check: async () => ({ callId: null, taskId: null, detail: "this space has no hub project" }),
      read: async () => ({ state: "done", text: "I could not open the image" }),
    };
    // The run answered without PASS or FAIL: no verdict, so it is asked again at the next check.
    expect(await imageVerdicts(db(), [rule()], [target()], { ...ask, check: async (...a) => (asked++, ask.check(...a)) })).toMatchObject([{ outcome: "unchecked" }]);
    expect(await rows("image")).toMatchObject([{ outcome: "unchecked", taskId: null }]);
    await imageVerdicts(db(), [rule()], [target()], { ...ask, check: async (...a) => (asked++, ask.check(...a)) });
    expect(asked).toBe(1);
    // A check that could not start stays unchecked: there is no pass kept to stand in for a real verdict later.
    expect((await rows("image")).every((r) => r.outcome === "unchecked")).toBe(true);
  });
});
