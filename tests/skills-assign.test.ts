import { randomUUID } from "node:crypto";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { toolEvent } from "@/components/thread/ThreadLog";
import * as schema from "@/db/schema";
import { crewOf, profileBody, profilePatch, type HubProfile } from "@/lib/crew/profiles";
import { translator } from "@/lib/i18n";
import { defaultAgents, skillsByRole } from "@/lib/skills/model";
import { fakeHub, SKILL_MD } from "./skills-fixtures";

// Skills for the crew (a5), their assignment: a skill that is on, live on the hub and assigned to a crew agent is
// a name in that agent's skill axis, which the crew sync writes to its hub profile; the hub then shows the agent the
// skill, and the thread names the skill when the agent reads it. The route and the crew read run on a real
// PostgreSQL when TEST_DATABASE_URL names a server this test may create a scratch database on.

const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool | null,
  session: { token: "t", login: "an.tran", admin: false, expiresAt: "2099-01-01T00:00:00Z" },
  role: "member" as string,
  denied: false,
  hub: null as null | import("@/lib/dlp").HubCall,
  resyncs: [] as (string | undefined)[],
}));

vi.mock("@/lib/session", () => ({ currentSession: async () => h.session }));
vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => (h.pool ? d(h.pool, { schema: s }) : ({} as never)) };
});
vi.mock("@/lib/guard", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  const { eq: e } = await import("drizzle-orm");
  const { NextResponse } = await import("next/server");
  const rank = ["viewer", "member", "team_lead", "creative_director", "cmo"];
  return {
    guardSpaceRow: async (_req: Request, slug: string, need: string) => {
      if (rank.indexOf(h.role) < rank.indexOf(need)) return { ok: false, response: NextResponse.json({ error: "forbidden" }, { status: 403 }) };
      const [space] = await d(h.pool!, { schema: s }).select().from(s.spaces).where(e(s.spaces.slug, slug));
      return { ok: true, session: h.session, role: h.role, space };
    },
  };
});
vi.mock("@/lib/access/guard", async () => {
  const { NextResponse } = await import("next/server");
  return { refuseWithout: async () => (h.denied ? NextResponse.json({ error: "your permission profile does not allow this (skill)" }, { status: 403 }) : null) };
});
vi.mock("@/lib/hub-as", () => ({ hubAs: () => h.hub }));
vi.mock("@/lib/connectors/crew-sync", () => ({
  reapplyCrewModels: async (_d: unknown, _hub: unknown, only?: string) => {
    h.resyncs.push(only);
    return { spaces: 1, blocked: [], failed: [] };
  },
}));

const space = { slug: "northwind-retail", name: "Northwind Retail" };

describe("a skill on and assigned is a name in the agent's skill axis", () => {
  it("names only the skills that are on, live and assigned, sorted, per role", () => {
    const byRole = skillsByRole([
      { name: "launch-copy", status: "enabled", liveVersionId: "v1", agents: ["copywriter", "lead"] },
      { name: "ad-variants", status: "enabled", liveVersionId: "v2", agents: ["copywriter"] },
      { name: "draft-only", status: "in_review", liveVersionId: null, agents: ["copywriter"] },
      { name: "turned-off", status: "off", liveVersionId: "v3", agents: ["copywriter"] },
      { name: "never-live", status: "enabled", liveVersionId: null, agents: ["visual"] },
    ]);
    expect(byRole.copywriter).toEqual(["ad-variants", "launch-copy"]);
    expect(byRole.lead).toEqual(["launch-copy"]);
    expect(byRole.visual).toEqual([]);
    expect(byRole.compliance).toEqual([]);
    expect(defaultAgents("compliance")).toEqual(["compliance"]);
    expect(defaultAgents("strategy")).toEqual(["lead"]);
  });

  it("writes the skill axis of each crew profile, and a change of it is a patch of the profile", () => {
    const before = crewOf(space);
    expect(before.every((m) => m.permissions.skill.mode === "allowlist" && m.permissions.skill.allow.length === 0)).toBe(true);
    const after = crewOf(space, undefined, { copywriter: ["launch-copy", "ad-variants"] });
    const copy = after.find((m) => m.role === "copywriter")!;
    expect(copy.permissions.skill).toEqual({ mode: "allowlist", allow: ["ad-variants", "launch-copy"] });
    expect(after.find((m) => m.role === "visual")!.permissions.skill.allow).toEqual([]);
    // Only the skill axis changes: the tools, the credentials and the projects stay closed as they were.
    const old = before.find((m) => m.role === "copywriter")!;
    expect({ ...copy.permissions, skill: old.permissions.skill }).toEqual(old.permissions);

    const onHub: HubProfile = { ...profileBody(old), version: 4 };
    expect(profilePatch(onHub, old)).toBeNull();
    expect(profilePatch(onHub, copy)).toEqual({ permissions: copy.permissions });
    expect(profilePatch({ ...profileBody(copy), version: 5, permissions: { ...copy.permissions, skill: { mode: "allowlist", allow: ["launch-copy", "ad-variants"] } } }, copy)).toBeNull();
  });

  it("names the skill an agent read in the thread", () => {
    for (const locale of ["en", "vi"] as const) {
      const t = translator(locale);
      const line = toolEvent(t, { kind: "tool", id: "t1", name: "skill_read", agent: "copywriter", args: { skill: "launch-copy", file: "references/voice.md" }, result: "# Voice", done: true, failed: false, at: null });
      expect(line.summary).toContain("launch-copy");
      expect(line.result).toBe("references/voice.md");
      expect(line.tool).toBe("skill");
    }
    const t = translator("en");
    expect(toolEvent(t, { kind: "tool", id: "t2", name: "skill_read", agent: "lead", args: { skill: "launch-copy", file: "SKILL.md" }, result: "", done: true, failed: false, at: null })).toMatchObject({ summary: "used the skill launch-copy", result: undefined });
  });
});

// The assign route and the crew read on PostgreSQL.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("assigning a skill on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool!, { schema });
  const ctxOf = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
  const post = (body: unknown) => new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: JSON.stringify(body) });
  const ids: Record<string, string> = {};

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [sp] = await db().insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail", hubProject: "lumen-retail" }).returning();
    const [me] = await db().insert(schema.members).values({ hubLogin: "an.tran", displayName: "An Tran" }).returning();
    const [source] = await db().insert(schema.skillSources).values({ spaceId: sp!.id, kind: "upload", label: "Offline pack", createdBy: me!.id }).returning();
    const files = [{ path: "SKILL.md", encoding: "utf8" as const, content: SKILL_MD("launch-copy") }];
    const [skill] = await db().insert(schema.skills).values({ spaceId: sp!.id, sourceId: source!.id, name: "launch-copy", description: "Launch copy.", category: "content", status: "enabled", agents: ["copywriter"] }).returning();
    const [v] = await db().insert(schema.skillVersions).values({ skillId: skill!.id, version: "2.13.5", origin: "install", status: "live", files, reviewed: files, authorId: me!.id }).returning();
    await db().update(schema.skills).set({ liveVersionId: v!.id });
    const [off] = await db().insert(schema.skills).values({ spaceId: sp!.id, sourceId: source!.id, name: "paid-ads", description: "Paid ads.", category: "paid", status: "in_review", agents: ["visual"] }).returning();
    Object.assign(ids, { space: sp!.id, skill: skill!.id, off: off!.id });
  }, 60_000);

  afterAll(async () => {
    await h.pool?.end();
    await adminPool.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool.end();
  });

  beforeEach(() => {
    h.role = "member";
    h.denied = false;
    h.hub = fakeHub().hub;
    h.resyncs = [];
  });

  it("gives the crew read the skills of the space for its skill axis", async () => {
    const { crewOfSpace } = await import("@/lib/crew/campaign");
    const { crew } = await crewOfSpace(db(), ids.space!);
    expect(crew.find((m) => m.role === "copywriter")!.permissions.skill.allow).toEqual(["launch-copy"]);
    expect(crew.find((m) => m.role === "visual")!.permissions.skill.allow).toEqual([]);
  });

  it("assigns a skill that is on, and writes the crew's profiles on the hub again", async () => {
    const { POST } = await import("@/app/api/skills/[id]/route");
    const res = await POST(post({ action: "assign", agents: ["copywriter", "lead", "copywriter"] }), ctxOf({ id: ids.skill! }));
    expect(res.status).toBe(200);
    const out = await res.json();
    expect(out.skill.agents).toEqual(["copywriter", "lead"]);
    expect(out.crew).toEqual({ spaces: 1, blocked: [], failed: [] });
    expect(h.resyncs).toEqual([ids.space]);
    const { crewOfSpace } = await import("@/lib/crew/campaign");
    const { crew } = await crewOfSpace(db(), ids.space!);
    expect(crew.find((m) => m.role === "lead")!.permissions.skill.allow).toEqual(["launch-copy"]);
  });

  it("assigns a skill not on yet without touching the hub, and turns one off out of every axis", async () => {
    const { POST } = await import("@/app/api/skills/[id]/route");
    expect((await POST(post({ action: "assign", agents: ["visual", "copywriter"] }), ctxOf({ id: ids.off! }))).status).toBe(200);
    expect(h.resyncs).toEqual([]);
    const disabled = await POST(post({ action: "disable" }), ctxOf({ id: ids.skill! }));
    expect((await disabled.json()).skill.status).toBe("off");
    expect(h.resyncs).toEqual([ids.space]);
    const { crewOfSpace } = await import("@/lib/crew/campaign");
    const { crew } = await crewOfSpace(db(), ids.space!);
    expect(crew.every((m) => m.permissions.skill.allow.length === 0)).toBe(true);
    // Back on from its live version, without a new review.
    const on = await POST(post({ action: "enable" }), ctxOf({ id: ids.skill! }));
    expect((await on.json()).skill.status).toBe("enabled");
  });

  it("refuses a viewer, a writer whose profile has no skill switch, and an unknown agent", async () => {
    const { POST } = await import("@/app/api/skills/[id]/route");
    h.role = "viewer";
    expect((await POST(post({ action: "assign", agents: ["lead"] }), ctxOf({ id: ids.skill! }))).status).toBe(403);
    h.role = "member";
    h.denied = true;
    expect((await POST(post({ action: "assign", agents: ["lead"] }), ctxOf({ id: ids.skill! }))).status).toBe(403);
    h.denied = false;
    expect((await POST(post({ action: "assign", agents: ["intern"] }), ctxOf({ id: ids.skill! }))).status).toBe(400);
    expect(h.resyncs).toEqual([]);
  });
});
