import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { eq } from "drizzle-orm";
import { drizzle } from "drizzle-orm/node-postgres";
import { migrate } from "drizzle-orm/node-postgres/migrator";
import { Pool } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import * as schema from "@/db/schema";
import type { Bucket } from "@/lib/dam/s3";
import { vaultFrom } from "@/lib/connectors/vault";
import { driveFileSlug, importedDocs } from "@/lib/drive/graph";
import { cleanName, cleanPath, due, formatBytes, MAX_IMPORT_FILE, parseCredential, parseScope, planImport, previewKind, scopeLabel, type SourceItem } from "@/lib/drive/model";
import { SignInError, type Source } from "@/lib/drive/sources";
import { campaignSlug, spaceSlug } from "@/lib/kg/creative";
import { declaredLinks } from "@/lib/kg/typed";

// The Drive of a brand space (step 9): folders of the space and of its campaigns, files whose saves are versions, and
// read-only one-way imports of a company drive, indexed into the project graph under the space's audience. The pure
// parts run everywhere; the store runs on a real PostgreSQL when TEST_DATABASE_URL names a server this test may create
// a scratch database on.

const h = vi.hoisted(() => ({
  pool: null as unknown as import("pg").Pool | null,
  session: { token: "t", login: "linh.tran", name: "Linh Tran", admin: false, expiresAt: "2099-01-01T00:00:00Z" },
  role: "team_lead",
  space: { id: "", slug: "northwind-retail", name: "Northwind Retail", hubProject: null as string | null },
}));

vi.mock("@/lib/session", () => ({ currentSession: async () => h.session }));
vi.mock("@/db/client", async () => {
  const { drizzle: d } = await import("drizzle-orm/node-postgres");
  const s = await import("@/db/schema");
  return { db: () => (h.pool ? d(h.pool, { schema: s }) : ({} as never)) };
});
vi.mock("@/lib/guard", () => ({
  guardSpaceRow: async () => ({ ok: true, session: h.session, role: h.role, space: h.space }),
}));

const item = (over: Partial<SourceItem> = {}): SourceItem => ({
  id: "src-1",
  path: "Brand/Spring/kv.png",
  name: "kv.png",
  size: 1000,
  tag: "etag-1",
  contentType: "image/png",
  ...over,
});

describe("one pass of an import", () => {
  it("adds what is new, updates what changed, counts what did not, and never deletes", () => {
    const listed = [item(), item({ id: "src-2", tag: "etag-2b" }), item({ id: "src-3", tag: "same" })];
    const known = [
      { externalId: "src-2", externalTag: "etag-2a" },
      { externalId: "src-3", externalTag: "same" },
      { externalId: "src-gone", externalTag: "x" },
    ];
    const plan = planImport(listed, known);
    expect(plan.add.map((i) => i.id)).toEqual(["src-1"]);
    expect(plan.update.map((i) => i.id)).toEqual(["src-2"]);
    expect(plan.unchanged).toBe(1);
    expect(plan.skipped).toEqual([]);
  });

  it("skips a file over 5 GB and leaves what is past the limit for the next pass", () => {
    const listed = [item({ id: "big", size: MAX_IMPORT_FILE + 1 }), item({ id: "a" }), item({ id: "b" }), item({ id: "c" })];
    const plan = planImport(listed, [], 2);
    expect(plan.add.map((i) => i.id)).toEqual(["a", "b"]);
    expect(plan.skipped.map((s) => [s.item.id, s.reason])).toEqual([
      ["big", "larger than 5 GB"],
      ["c", "left for the next pass"],
    ]);
  });

  it("is due when never synced or older than its schedule", () => {
    const now = new Date("2026-11-27T10:00:00Z");
    expect(due(null, 24, now)).toBe(true);
    expect(due(new Date("2026-11-27T00:00:00Z"), 24, now)).toBe(false);
    expect(due(new Date("2026-11-26T09:00:00Z"), 24, now)).toBe(true);
  });
});

describe("scope, credential, names and preview", () => {
  it("reads each source's scope and refuses a bad one", () => {
    expect(parseScope("s3", { bucket: "lumen-brand-assets", prefix: "/spring//../kv/", region: "ap-southeast-1" })).toEqual({
      ok: true,
      scope: { provider: "s3", bucket: "lumen-brand-assets", prefix: "spring/kv/", region: "ap-southeast-1", endpoint: null },
    });
    expect(parseScope("s3", { bucket: "Bad_Bucket" })).toMatchObject({ ok: false });
    expect(parseScope("s3", { bucket: "lumen-brand", endpoint: "http://minio.lumenops.example" })).toMatchObject({ ok: false });
    expect(parseScope("gdrive", { folderId: "1AbC_d-9" })).toEqual({ ok: true, scope: { provider: "gdrive", folderId: "1AbC_d-9", sharedDriveId: null } });
    expect(parseScope("sharepoint", { tenant: "lumenops.example", siteId: "site", driveId: "drive", path: "Brand/" })).toMatchObject({
      ok: true,
      scope: { provider: "sharepoint", path: "Brand" },
    });
    expect(parseScope("sharepoint", { tenant: "lumen ops", siteId: "s", driveId: "d" })).toMatchObject({ ok: false });
    expect(parseScope("dropbox", {})).toMatchObject({ ok: false });
    expect(scopeLabel({ provider: "s3", bucket: "lumen-brand", prefix: "kv/", region: "us-east-1", endpoint: null })).toBe("s3://lumen-brand/kv/");
  });

  it("takes only the fields a source needs, and names a missing one without its value", () => {
    expect(parseCredential("s3", { accessKeyId: " AKIAFAKE ", secretAccessKey: "fake-secret", extra: "dropped" })).toEqual({
      ok: true,
      fields: { accessKeyId: "AKIAFAKE", secretAccessKey: "fake-secret" },
    });
    expect(parseCredential("gdrive", { clientId: "c", clientSecret: "s" })).toEqual({ ok: false, error: "the credential needs refreshToken" });
  });

  it("cleans paths and names", () => {
    expect(cleanPath("/a//./b/../c/")).toBe("a/b/c");
    expect(cleanName("  Spring/KV\u0000 final  ")).toBe("Spring KV final");
    expect(cleanName(" .. ")).toBeNull();
  });

  it("previews images, video and PDF, and never an SVG inline", () => {
    expect(previewKind("image/png")).toBe("image");
    expect(previewKind("video/mp4")).toBe("video");
    expect(previewKind("application/octet-stream", "brief.PDF")).toBe("pdf");
    expect(previewKind("image/svg+xml", "logo.svg")).toBe("none");
    expect(previewKind("application/zip")).toBe("none");
  });

  it("formats bytes", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(5 * 1024 ** 3)).toBe("5.0 GB");
    expect(formatBytes(null)).toBe("");
  });
});

describe("imported files in the project graph", () => {
  const space = { id: "s1", slug: "northwind-retail", name: "Northwind Retail", chatId: 42 };
  const rows = [
    { id: "f1", name: "kv.png", path: "Brand/Spring/kv.png", source: "sharepoint", campaignId: "c1" },
    { id: "f2", name: "guide.pdf", path: null, source: "s3", campaignId: null },
  ];

  it("writes each as an Artifact of its space and campaign, under the space's audience", () => {
    const docs = importedDocs(space, rows);
    expect(docs[0]).toMatchObject({
      slug: driveFileSlug("f1"),
      kind: "Artifact",
      text: "Read-only copy from SharePoint: Brand/Spring/kv.png.",
      links: { in_space: [spaceSlug("northwind-retail")], artifact_of: [campaignSlug("c1")] },
      audience: ["chat:42"],
      level: "internal",
    });
    expect(docs[1]!.links).toEqual({ in_space: [spaceSlug("northwind-retail")] });
    expect(importedDocs({ ...space, chatId: null }, rows)).toEqual([]);
  });

  it("uses only links the ontology allows from an Artifact", () => {
    const yaml = readFileSync("contracts/kg-ontology.yaml", "utf8");
    const rule = new Map(
      [...yaml.matchAll(/\{name:\s*([a-z_]+),\s*domain:\s*\[([^\]]*)\],\s*range:\s*\[([^\]]*)\]\}/g)].map((m) => [
        m[1]!,
        { domain: m[2]!.split(",").map((s) => s.trim()), range: m[3]!.split(",").map((s) => s.trim()) },
      ]),
    );
    const kindOf = new Map([
      [spaceSlug("northwind-retail"), "BrandSpace"],
      [campaignSlug("c1"), "Campaign"],
    ]);
    for (const d of importedDocs(space, rows)) {
      for (const { rel, slug } of declaredLinks(d.links)) {
        expect(rule.get(rel)?.domain, rel).toContain("Artifact");
        expect(rule.get(rel)?.range, rel).toContain(kindOf.get(slug));
      }
    }
  });
});

// The store on PostgreSQL.

const admin = process.env.TEST_DATABASE_URL;
const scratch = `cw_test_${randomUUID().replace(/-/g, "").slice(0, 12)}`;

describe.skipIf(!admin)("drive store on PostgreSQL", () => {
  let adminPool: Pool;
  const db = () => drizzle(h.pool!, { schema });
  const ids: Record<string, string> = {};
  const vault = vaultFrom({ CONNECTOR_MASTER_KEY: "ab".repeat(32) });
  const puts: string[] = [];
  const bucket = (): Bucket =>
    ({
      s3: {
        send: async (cmd: { input: { Key?: string } }) => {
          if (cmd.input.Key) puts.push(cmd.input.Key);
          return { ETag: '"e"', UploadId: "u" };
        },
      },
      bucket: "lumen-media",
    }) as unknown as Bucket;
  const addAsset = async (name: string) => {
    const id = randomUUID();
    await db()
      .insert(schema.assets)
      .values({ id, spaceId: ids.space!, objectKey: `spaces/${ids.space}/${id}/${name}`, name, contentType: "application/pdf", size: 10, status: "ready", createdBy: ids.member! });
    return id;
  };
  const bytes = (s: string): AsyncIterable<Uint8Array> => ({
    async *[Symbol.asyncIterator]() {
      yield new TextEncoder().encode(s);
    },
  });
  const fakeSource = (listed: () => SourceItem[], fail?: Error): Source => ({
    list: async () => {
      if (fail) throw fail;
      return listed();
    },
    read: async (i) => ({ body: bytes(i.tag), contentType: i.contentType }),
  });

  beforeAll(async () => {
    adminPool = new Pool({ connectionString: admin, max: 1 });
    await adminPool.query(`CREATE DATABASE ${scratch}`);
    const url = new URL(admin!);
    url.pathname = `/${scratch}`;
    h.pool = new Pool({ connectionString: url.toString(), max: 4 });
    await migrate(drizzle(h.pool), { migrationsFolder: "drizzle" });
    const [space] = await db().insert(schema.spaces).values({ slug: "northwind-retail", name: "Northwind Retail" }).returning();
    const [m] = await db().insert(schema.members).values({ hubLogin: "linh.tran", displayName: "Linh Tran" }).returning();
    await db().insert(schema.spaceMembers).values({ spaceId: space!.id, memberId: m!.id, role: "team_lead" });
    const [c] = await db().insert(schema.campaigns).values({ spaceId: space!.id, title: "Spring card launch", sop: "key-visual", createdBy: m!.id }).returning();
    ids.space = space!.id;
    ids.member = m!.id;
    ids.campaign = c!.id;
    h.space = { ...h.space, id: space!.id };
  });

  afterAll(async () => {
    await h.pool?.end();
    h.pool = null;
    await adminPool.query(`DROP DATABASE IF EXISTS ${scratch} WITH (FORCE)`);
    await adminPool.end();
  });

  it("makes a campaign folder whose subfolder keeps the campaign, and refuses a twin name", async () => {
    const { createFolder, driveTree } = await import("@/lib/drive/store");
    const top = await createFolder(db(), { spaceId: ids.space!, parentId: null, campaignId: ids.campaign!, name: "Spring", login: "linh.tran" });
    if ("error" in top) throw new Error(top.error);
    const sub = await createFolder(db(), { spaceId: ids.space!, parentId: top.id, campaignId: null, name: "Finals", login: "linh.tran" });
    if ("error" in sub) throw new Error(sub.error);
    ids.folder = top.id;
    expect(await createFolder(db(), { spaceId: ids.space!, parentId: null, campaignId: ids.campaign!, name: "Spring", login: "linh.tran" })).toMatchObject({ status: 409 });
    expect(await createFolder(db(), { spaceId: ids.space!, parentId: null, campaignId: randomUUID(), name: "Other", login: "linh.tran" })).toMatchObject({ status: 404 });
    const tree = await driveTree(db(), ids.space!);
    expect(tree.folders.find((f) => f.id === sub.id)).toMatchObject({ campaignId: ids.campaign, campaign: "Spring card launch", parentId: top.id });
  });

  it("keeps every save as a version, and a restore as a new version", async () => {
    const { addFile, addVersion, fileDetail, restoreVersion } = await import("@/lib/drive/store");
    const v1 = await addAsset("brief.pdf");
    const file = await addFile(db(), { spaceId: ids.space!, folderId: ids.folder!, assetId: v1, memberId: ids.member! });
    if ("error" in file) throw new Error(file.error);
    const v2 = await addAsset("brief.pdf");
    expect(await addVersion(db(), { spaceId: ids.space!, fileId: file.id, assetId: v2, memberId: ids.member!, note: "legal edits" })).toEqual({ version: 2 });
    expect(await restoreVersion(db(), { spaceId: ids.space!, fileId: file.id, version: 2, memberId: ids.member! })).toMatchObject({ status: 409 });
    expect(await restoreVersion(db(), { spaceId: ids.space!, fileId: file.id, version: 1, memberId: ids.member! })).toEqual({ version: 3 });
    const detail = await fileDetail(db(), ids.space!, file.id);
    expect(detail?.file).toMatchObject({ currentVersion: 3, versions: 3, assetId: v1, readOnly: false, source: "upload" });
    expect(detail?.versions.map((v) => [v.version, v.assetId, v.restoredFrom, v.note])).toEqual([
      [3, v1, 1, null],
      [2, v2, null, "legal edits"],
      [1, v1, null, null],
    ]);
  });

  it("imports one way into a read-only folder, updates what changed, and never sends the credential back", async () => {
    const { addFile, addVersion, createFolder, createImport, listImports, runImport } = await import("@/lib/drive/store");
    const scope = parseScope("s3", { bucket: "lumen-brand-assets", prefix: "spring" });
    if (!scope.ok) throw new Error(scope.error);
    const made = await createImport(db(), vault, {
      spaceId: ids.space!,
      provider: "s3",
      name: "Brand archive",
      scope: scope.scope,
      credential: { accessKeyId: "AKIAFAKE", secretAccessKey: "fake-secret" },
      everyHours: 24,
      login: "linh.tran",
    });
    if ("error" in made) throw new Error(made.error);
    const [stored] = await db().select().from(schema.driveImports).where(eq(schema.driveImports.id, made.id));
    expect(JSON.stringify(stored!.credential)).not.toContain("fake-secret");

    let listed = [item({ id: "spring/kv.png", path: "spring/kv.png" }), item({ id: "spring/guide.pdf", path: "spring/guide.pdf", name: "guide.pdf", contentType: "application/pdf", tag: "g1" })];
    const deps = { bucket, vault, source: () => fakeSource(() => listed) };
    expect(await runImport(db(), deps, ids.space!, made.id, ids.member!)).toMatchObject({ added: 2, updated: 0, unchanged: 0, status: "connected", error: null });
    expect(puts.some((k) => k.endsWith("/kv.png"))).toBe(true);

    listed = [listed[0]!, { ...listed[1]!, tag: "g2" }];
    expect(await runImport(db(), deps, ids.space!, made.id, ids.member!)).toMatchObject({ added: 0, updated: 1, unchanged: 1, status: "connected" });

    const files = await db().select().from(schema.driveFiles).where(eq(schema.driveFiles.importId, made.id));
    expect(files.every((f) => f.readOnly && f.source === "s3" && f.folderId === made.folderId)).toBe(true);
    const guide = files.find((f) => f.externalId === "spring/guide.pdf")!;
    expect(guide).toMatchObject({ currentVersion: 2, externalTag: "g2" });
    const [copied] = await db().select().from(schema.assets).where(eq(schema.assets.name, "guide.pdf"));
    expect(copied).toMatchObject({ origin: "import", status: "ready", provenance: { source: { provider: "s3", path: "spring/guide.pdf" } } });

    // Read only here: no new file, no new version, no subfolder in the import's folder.
    const other = await addAsset("note.pdf");
    expect(await addFile(db(), { spaceId: ids.space!, folderId: made.folderId, assetId: other, memberId: ids.member! })).toMatchObject({ status: 409 });
    expect(await addVersion(db(), { spaceId: ids.space!, fileId: guide.id, assetId: other, memberId: ids.member! })).toMatchObject({ status: 409 });
    expect(await createFolder(db(), { spaceId: ids.space!, parentId: made.folderId, campaignId: null, name: "Mine", login: "linh.tran" })).toMatchObject({ status: 409 });

    const [shown] = await listImports(db(), ids.space!);
    expect(shown).toMatchObject({ id: made.id, status: "connected", items: 2, folderId: made.folderId });
    expect(JSON.stringify(shown)).not.toMatch(/credential|AKIAFAKE|fake-secret/);
    ids.import = made.id;
  });

  it("runs one pass of an import at a time", async () => {
    const { runImport } = await import("@/lib/drive/store");
    let release!: () => void;
    const held = new Promise<void>((r) => (release = r));
    let listed!: () => void;
    const started = new Promise<void>((r) => (listed = r));
    const slow: Source = {
      list: async () => {
        listed();
        await held;
        return [];
      },
      read: async () => {
        throw new Error("nothing to read");
      },
    };
    const first = runImport(db(), { bucket, vault, source: () => slow }, ids.space!, ids.import!, ids.member!);
    await started;
    expect(await runImport(db(), { bucket, vault, source: () => fakeSource(() => []) }, ids.space!, ids.import!, ids.member!)).toEqual({ error: "this import is already running", status: 409 });
    release();
    expect(await first).toMatchObject({ status: "connected" });
    const [row] = await db().select().from(schema.driveImports).where(eq(schema.driveImports.id, ids.import!));
    expect(row!.runningSince).toBeNull();
  });

  it("asks to sign in again when the source refuses the credential", async () => {
    const { listImports, runImport } = await import("@/lib/drive/store");
    const deps = { bucket, vault, source: () => fakeSource(() => [], new SignInError("S3 refused the credential (403)")) };
    expect(await runImport(db(), deps, ids.space!, ids.import!, ids.member!)).toMatchObject({ status: "needs_sign_in", error: "S3 refused the credential (403)" });
    const other = vaultFrom({ CONNECTOR_MASTER_KEY: "cd".repeat(32) });
    expect(await runImport(db(), { bucket, vault: other, source: () => fakeSource(() => []) }, ids.space!, ids.import!, ids.member!)).toMatchObject({
      status: "needs_sign_in",
      error: "the stored credential does not open",
    });
    expect((await listImports(db(), ids.space!))[0]).toMatchObject({ status: "needs_sign_in", items: 2 });
  });

  it("lists the imported files for the graph and answers the board without the credential", async () => {
    const { importedRows } = await import("@/lib/drive/graph");
    const rows = await importedRows(db(), ids.space!);
    expect(rows.map((r) => [r.name, r.source, r.campaignId])).toEqual([
      ["kv.png", "s3", null],
      ["guide.pdf", "s3", null],
    ]);
    const { GET } = await import("@/app/api/spaces/[slug]/drive/route");
    const res = await GET(new Request("https://app.test/x", { headers: { host: "app.test" } }), { params: Promise.resolve({ slug: "northwind-retail" }) });
    expect(res.status).toBe(200);
    const text = await res.text();
    expect(text).not.toMatch(/AKIAFAKE|fake-secret|"credential"/);
    expect(JSON.parse(text)).toMatchObject({ imports: [{ name: "Brand archive", status: "needs_sign_in" }] });
  });
});
