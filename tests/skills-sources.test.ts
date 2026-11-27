import { randomUUID } from "node:crypto";
import { gunzipSync } from "node:zlib";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import { ArchiveError, packBundle, readPackage, readTar, unwrap } from "@/lib/skills/archive";
import { findSkillDirs, parseFrontMatter, readEvals, readManifest, toSkillFiles } from "@/lib/skills/format";
import { checkRef, checkUrl, compareTags, newerTag, tagsOf, type GitFetcher } from "@/lib/skills/git";
import { EVALS_JSON, fakeHub, SKILL_MD, zipOf } from "./skills-fixtures";

// Skills for the crew (a5), their sources: a Git URL pinned to a tag or a full commit, or a .tar.gz or .zip package
// uploaded for a network with no way out, read in the Agent Skills format without running anything. The install
// route runs on a real PostgreSQL when TEST_DATABASE_URL names a server this test may create a scratch database on.

const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool | null,
  session: { token: "t", login: "an.tran", admin: false, expiresAt: "2099-01-01T00:00:00Z" } as { token: string; login: string; admin: boolean; expiresAt: string } | null,
  role: "member" as string,
  denied: false,
  hub: null as null | import("@/lib/dlp").HubCall,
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
  return {
    guardSpaceRow: async (_req: Request, slug: string) => {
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
vi.mock("@/lib/connectors/crew-sync", () => ({ reapplyCrewModels: async () => ({ spaces: 1, blocked: [], failed: [] }) }));

const b = (s: string) => Buffer.from(s);

describe("a skill package is read, never run", () => {
  it("packs a bundle the same way every time, mode 0644, and reads it back", () => {
    const files = [
      { path: "SKILL.md", data: b(SKILL_MD("launch-copy")) },
      { path: "references/voice.md", data: b("# Voice\n") },
      { path: "evals/evals.json", data: b(EVALS_JSON) },
    ];
    const one = packBundle(files);
    const two = packBundle([...files].reverse());
    expect(one.equals(two)).toBe(true);
    const tar = gunzipSync(one);
    expect(tar.subarray(100, 107).toString()).toBe("0000644");
    expect(readTar(one).map((f) => f.path)).toEqual(["SKILL.md", "evals/evals.json", "references/voice.md"]);
    expect(readTar(one).every((f) => !f.executable)).toBe(true);
  });

  it("reads a zip with its execute bits, opening a single top folder", () => {
    const zip = zipOf([
      { path: "launch-copy/SKILL.md", data: b(SKILL_MD("launch-copy")) },
      { path: "launch-copy/run.sh", data: b("echo hi\n"), mode: 0o100755 },
    ]);
    const files = unwrap(readPackage(zip));
    expect(files.map((f) => f.path)).toEqual(["SKILL.md", "run.sh"]);
    expect(files.find((f) => f.path === "run.sh")!.executable).toBe(true);
  });

  it("refuses a link, a path that climbs out, and a name twice", () => {
    const link = zipOf([{ path: "SKILL.md", data: b("x"), mode: 0o120777 }]);
    expect(() => readPackage(link)).toThrow(ArchiveError);
    expect(() => readPackage(zipOf([{ path: "../SKILL.md", data: b("x") }]))).toThrow(/'\.\.'/);
    expect(() => readPackage(zipOf([{ path: "/etc/passwd", data: b("x") }]))).toThrow(/absolute/);
    expect(() => readPackage(zipOf([{ path: "a.md", data: b("x") }, { path: "A.md", data: b("y") }]))).toThrow(/twice/);
    expect(() => readPackage(Buffer.from("not a package at all, just words"))).toThrow(ArchiveError);
    // A central directory that points past the end of the file is a damaged package, not a crash.
    const zip = zipOf([{ path: "SKILL.md", data: b("x") }]);
    const cd = zip.indexOf(Buffer.from([0x50, 0x4b, 0x01, 0x02]));
    const far = Buffer.from(zip);
    far.writeUInt32LE(0xfffffff0, cd + 42);
    expect(() => readPackage(far)).toThrow(ArchiveError);
    const long = Buffer.from(zip);
    long.writeUInt32LE(0xffff, cd + 20);
    expect(() => readPackage(long)).toThrow(ArchiveError);
  });

  it("reads the front matter: nested metadata, a folded description, a tools list", () => {
    const fm = parseFrontMatter(SKILL_MD("launch-copy").replace("metadata:", "allowed-tools: [Read, Bash]\nmetadata:"))!;
    expect(fm.meta.name).toBe("launch-copy");
    expect(fm.meta.description).toBe("Writes launch copy for a retail bank product. Use it when the brief asks for a launch.");
    expect(fm.meta.metadata).toEqual({ version: "2.13.5", category: "content" });
    const { manifest, problems } = readManifest([{ path: "SKILL.md", encoding: "utf8", content: SKILL_MD("launch-copy").replace("metadata:", "allowed-tools:\n  - Read\n  - Bash\nmetadata:") }]);
    expect(problems).toEqual([]);
    expect(manifest).toEqual({ name: "launch-copy", description: expect.stringContaining("launch copy"), version: "2.13.5", category: "content", allowedTools: ["Read", "Bash"] });
  });

  it("says what keeps a folder from being a skill", () => {
    expect(readManifest([]).problems[0]).toMatch(/no SKILL.md/);
    expect(readManifest([{ path: "SKILL.md", encoding: "utf8", content: "# no front matter" }]).problems[0]).toMatch(/front matter/);
    expect(readManifest([{ path: "SKILL.md", encoding: "utf8", content: "---\nname: synced\ndescription: x\n---\n" }]).problems[0]).toMatch(/not a skill name/);
  });

  it("finds the skills of a repository and their evals", () => {
    const files = [{ path: "README.md" }, { path: "skills/launch-copy/SKILL.md" }, { path: "skills/paid-ads/SKILL.md" }, { path: "a/b/c/d/SKILL.md" }];
    expect(findSkillDirs(files)).toEqual(["skills/launch-copy", "skills/paid-ads"]);
    const ev = readEvals(toSkillFiles([{ path: "evals/evals.json", data: b(EVALS_JSON), executable: false }]));
    expect(ev.cases).toEqual([{ id: "1", prompt: "Write a launch headline for a card.", expected: "A headline.", expectations: ["Is under 12 words."], origin: "skill" }]);
  });

  it("keeps binary files as base64 and leaves the hub's skipped names out", () => {
    const files = toSkillFiles([
      { path: "assets/logo.png", data: Buffer.from([0x89, 0x50, 0x00, 0x01]), executable: false },
      { path: ".DS_Store", data: b("x"), executable: false },
      { path: "__pycache__/a.pyc", data: b("x"), executable: false },
    ]);
    expect(files).toEqual([{ path: "assets/logo.png", encoding: "base64", content: Buffer.from([0x89, 0x50, 0x00, 0x01]).toString("base64") }]);
  });
});

describe("a Git source is pinned", () => {
  it("takes https URLs of the allowed hosts only, with no credential", () => {
    expect(checkUrl("https://github.com/lumen-labs/marketing-skills.git/")).toEqual({ url: "https://github.com/lumen-labs/marketing-skills.git" });
    expect(checkUrl("http://github.com/lumen-labs/x")).toEqual({ error: expect.stringMatching(/https/) });
    expect(checkUrl("https://user:pw@github.com/lumen-labs/x")).toEqual({ error: expect.stringMatching(/credential/) });
    expect(checkUrl("https://git.lumenops.example/x")).toEqual({ error: expect.stringMatching(/allowed Git hosts/) });
    expect(checkUrl("ssh://git@github.com/x")).toEqual({ error: expect.stringMatching(/https/) });
  });

  it("pins a tag or a full commit, and finds a newer release", () => {
    expect(checkRef("v2.13.5")).toBeNull();
    expect(checkRef("a".repeat(40))).toBeNull();
    expect(checkRef("main..x")).not.toBeNull();
    expect(checkRef("-x")).not.toBeNull();
    const tags = tagsOf(
      [`${"1".repeat(40)}\trefs/tags/2.13.5`, `${"2".repeat(40)}\trefs/tags/2.14.0`, `${"3".repeat(40)}\trefs/tags/2.14.0^{}`, `${"4".repeat(40)}\trefs/tags/2.15.0-rc.1`].join("\n"),
    );
    expect(tags).toContainEqual({ tag: "2.14.0", commit: "3".repeat(40) });
    expect(newerTag("2.13.5", tags)).toEqual({ tag: "2.14.0", commit: "3".repeat(40) });
    expect(newerTag("2.14.0", tags)).toBeNull();
    expect(compareTags("v2.10.0", "2.9.9")).toBeGreaterThan(0);
  });
});

// The install route on PostgreSQL.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("installing skills on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool!, { schema });
  const COMMIT = "c".repeat(40);
  const repo = [
    { path: "marketing-skills-2.13.5/README.md", data: b("# skills\n"), executable: false },
    { path: "marketing-skills-2.13.5/skills/launch-copy/SKILL.md", data: b(SKILL_MD("launch-copy", "Read [our guide](https://lumenops.example/guide) first.")), executable: false },
    { path: "marketing-skills-2.13.5/skills/launch-copy/evals/evals.json", data: b(EVALS_JSON), executable: false },
    { path: "marketing-skills-2.13.5/skills/scraper/SKILL.md", data: b(SKILL_MD("scraper")), executable: false },
    { path: "marketing-skills-2.13.5/skills/scraper/scripts/scrape.py", data: b("import requests\n"), executable: false },
  ];
  const git: GitFetcher & { asked: string[] } = {
    asked: [],
    async resolve(url, ref) {
      this.asked.push(`${url}@${ref}`);
      if (ref === "main") throw new (await import("@/lib/skills/git")).SourceError("the remote has no tag main: pin a tag or a full commit, never a branch");
      return { ref, commit: COMMIT, kind: "tag" };
    },
    async files() {
      return repo;
    },
    async tags() {
      return [{ tag: "2.13.5", commit: COMMIT }];
    },
  };
  const ctx = (params: Record<string, string>) => ({ params: Promise.resolve(params) }) as never;
  const post = (body: unknown) => new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: JSON.stringify(body) });

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    await db().insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail", hubProject: "lumen-retail" });
    await db().insert(schema.members).values({ hubLogin: "an.tran", displayName: "An Tran" });
    (await import("@/lib/skills/git")).sources.git = git;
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
  });

  it("refuses a branch, a bad URL, and a writer whose profile has no skill switch", async () => {
    const { POST } = await import("@/app/api/spaces/[slug]/skills/route");
    const branch = await POST(post({ kind: "git", url: "https://github.com/lumen-labs/marketing-skills", ref: "main" }), ctx({ slug: "northwind-retail" }));
    expect(branch.status).toBe(422);
    expect((await branch.json()).error).toMatch(/never a branch/);
    expect((await POST(post({ kind: "git", url: "https://git.lumenops.example/x", ref: "2.13.5" }), ctx({ slug: "northwind-retail" }))).status).toBe(400);
    h.denied = true;
    expect((await POST(post({ kind: "git", url: "https://github.com/lumen-labs/marketing-skills", ref: "2.13.5" }), ctx({ slug: "northwind-retail" }))).status).toBe(403);
  });

  it("installs each skill of a pinned tag, reviewed, with its evals started on the hub", async () => {
    const fake = fakeHub();
    h.hub = fake.hub;
    const { POST } = await import("@/app/api/spaces/[slug]/skills/route");
    const res = await POST(post({ kind: "git", url: "https://github.com/lumen-labs/marketing-skills", ref: "2.13.5" }), ctx({ slug: "northwind-retail" }));
    expect(res.status).toBe(201);
    const out = await res.json();
    expect(out.source).toMatchObject({ kind: "git", url: "https://github.com/lumen-labs/marketing-skills", ref: "2.13.5", commit: COMMIT });
    expect(out.installed.map((s: { name: string; status: string }) => [s.name, s.status])).toEqual([
      ["launch-copy", "evaluating"],
      ["scraper", "blocked"],
    ]);
    const [launch] = await db().select().from(schema.skills).where(eq(schema.skills.name, "launch-copy"));
    expect(launch).toMatchObject({ status: "in_review", liveVersionId: null, dir: "skills/launch-copy", category: "content", agents: ["copywriter"] });
    const [v] = await db().select().from(schema.skillVersions).where(eq(schema.skillVersions.skillId, launch!.id));
    expect(v).toMatchObject({ origin: "install", version: "2.13.5", ref: "2.13.5", commit: COMMIT });
    expect(v!.files.map((f) => f.path)).toEqual(["SKILL.md", "evals/evals.json"]);
    expect(v!.reviewed!.find((f) => f.path === "SKILL.md")!.content).not.toContain("https://");
    // One answer run per case (the skill's own and the workspace's), by Copywriter's profile, through the DLP step.
    const answers = [...fake.log.runs.values()];
    expect(answers.length).toBe(v!.evals!.cases.length);
    expect(answers.every((r) => r.profile === "northwind-retail-copywriter")).toBe(true);
    expect(fake.log.calls.filter((c) => c.path.endsWith("/dlp/inspect")).length).toBe(answers.length);
    expect(v!.evals!.cases.map((c) => c.origin)).toEqual(["skill", "workspace", "workspace"]);
  });

  it("installs an uploaded .tar.gz, and tells a package without a skill", async () => {
    const { POST } = await import("@/app/api/spaces/[slug]/skills/route");
    const form = (name: string, data: Buffer) => {
      const f = new FormData();
      f.set("package", new File([new Uint8Array(data)], name));
      f.set("label", "Offline pack");
      return new Request("https://app.test/x", { method: "POST", headers: { host: "app.test", origin: "https://app.test" }, body: f });
    };
    const pack = packBundle([{ path: "SKILL.md", data: b(SKILL_MD("branch-notice")) }]);
    const res = await POST(form("branch-notice.tar.gz", pack), ctx({ slug: "northwind-retail" }));
    expect(res.status).toBe(201);
    const out = await res.json();
    expect(out.source).toMatchObject({ kind: "upload", label: "Offline pack", url: null });
    expect(out.installed[0]).toMatchObject({ name: "branch-notice", status: "evaluating" });
    const empty = await POST(form("empty.zip", zipOf([{ path: "README.md", data: b("x") }])), ctx({ slug: "northwind-retail" }));
    expect(empty.status).toBe(400);
    expect((await empty.json()).skipped[0].why).toMatch(/no SKILL.md/);
    expect((await POST(form("tool.exe", pack), ctx({ slug: "northwind-retail" }))).status).toBe(400);
  });
});
