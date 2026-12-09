import { describe, expect, it, vi } from "vitest";
import { parseConsent, releaseGap } from "@/lib/assets/rights";
import { releaseGaps } from "@/lib/assets/store";
import { PART_ATTEMPTS, uploadAsset } from "@/lib/dam/upload-client";
import { ensureCampaignFolder } from "@/lib/drive/store";
import { requestNodeAccess } from "@/lib/kg/access-request";
import { angleSlug, assetSlug, briefSlug, campaignSlug, spaceDocs, type SpaceData } from "@/lib/kg/creative";
import type { NodeDetail } from "@/lib/kg/detail";
import { indexDeclared, typedOf } from "@/lib/kg/explore";
import { nodeId } from "@/lib/kg/kinds";
import { seedFrom, seedHref, threadSeed } from "@/lib/kg/seed";
import { SLUG, docHash, renderDoc } from "@/lib/kg/typed";

const SPACE = "11111111-1111-4111-8111-111111111111";
const OTHER = "99999999-9999-4999-8999-999999999999";
const C1 = "22222222-2222-4222-8222-222222222222";
const V1 = "33333333-3333-4333-8333-333333333333";
const A1 = "44444444-4444-4444-8444-444444444444";

function data(over: Partial<SpaceData> = {}): SpaceData {
  return {
    space: { id: SPACE, slug: "northwind", name: "Northwind", chatId: 42 },
    campaigns: [
      {
        id: C1,
        title: "Autumn travel card",
        sop: "integrated-campaign",
        status: "draft",
        createdBy: "linh",
        steps: [
          { step: "context", payload: { notes: "Goal: 10k new card holders by December." } },
          { step: "empathy", payload: { notes: "People fear hidden fees." } },
          { step: "angle", payload: { notes: "No fee surprises, ever.", scores: { insight: 4, brand_fit: 4, distinctive: 4, simple: 4, channel_fit: 4, feasible: 4, compliant: 4 } } },
        ],
      },
    ],
    versions: [{ id: V1, campaignId: C1, version: 1, format: "kv", note: null, createdBy: "linh", reverted: false, assetId: A1 }],
    approvals: [],
    assets: [{ id: A1, name: "kv-hero.png", contentType: "image/png", origin: "upload", licence: "Stock licence", expiresAt: null, channels: ["social", "web"], regions: ["worldwide"] }],
    bannedTerms: [],
    standards: [],
    ...over,
  };
}

const byKind = (docs: ReturnType<typeof spaceDocs>, kind: string) => docs.filter((d) => d.kind === kind);

describe("brief and angle in the graph", () => {
  const docs = spaceDocs(data());

  it("writes the brief and the angle of a campaign as nodes linked to it", () => {
    const [brief] = byKind(docs, "Brief");
    const [angle] = byKind(docs, "Angle");
    expect(brief!.slug).toBe(briefSlug(C1));
    expect(brief!.links.brief_of).toEqual([campaignSlug(C1)]);
    expect(angle!.slug).toBe(angleSlug(C1));
    expect(angle!.links.angle_of).toEqual([campaignSlug(C1)]);
    expect(angle!.text).toContain("Scored 28 of 35");
    expect(docs.find((d) => d.kind === "Campaign")!.links.uses).toContain(briefSlug(C1));
  });

  it("links a version to the angle it is built on", () => {
    const [artifact] = byKind(docs, "Artifact");
    expect(artifact!.links.built_on).toEqual([angleSlug(C1)]);
  });

  it("keeps a confidential brief's text out of the document", () => {
    const d = data();
    d.campaigns[0]!.steps[0]!.payload.confidential = true;
    const [brief] = byKind(spaceDocs(d), "Brief");
    expect(brief!.level).toBe("confidential");
    expect(renderDoc(brief!)).not.toContain("10k new card holders");
  });

  it("writes no brief or angle for a campaign that has neither", () => {
    const d = data();
    d.campaigns[0]!.steps = [];
    expect(byKind(spaceDocs(d), "Brief")).toHaveLength(0);
    expect(byKind(spaceDocs(d), "Angle")).toHaveLength(0);
    expect(byKind(spaceDocs(d), "Artifact")[0]!.links.built_on).toBeUndefined();
  });

  it("gives every new document a valid slug, the space's audience and a stable hash", () => {
    for (const d of docs) {
      expect(d.slug).toMatch(SLUG);
      expect(d.audience).toEqual(["chat:42"]);
      expect(docHash(d)).toBe(docHash({ ...d }));
    }
  });
});

describe("library assets in the graph", () => {
  const docs = spaceDocs(data());

  it("writes an asset with its usage rights and links the version that uses it", () => {
    const [asset] = byKind(docs, "Asset");
    expect(asset!.slug).toBe(assetSlug(A1));
    expect(asset!.text).toContain("Rights ok: Stock licence, perpetual, channels social web, regions worldwide.");
    expect(byKind(docs, "Artifact")[0]!.links.uses).toEqual([assetSlug(A1)]);
  });

  it("says when an asset has no rights or its rights ran out", () => {
    const none = spaceDocs(data({ assets: [{ id: A1, name: "x.png", contentType: "image/png", origin: "upload", licence: null, expiresAt: null, channels: [], regions: [] }] }));
    expect(byKind(none, "Asset")[0]!.text).toContain("No usage rights recorded.");
    const past = spaceDocs(data({ assets: [{ id: A1, name: "x.png", contentType: "image/png", origin: "upload", licence: "Old", expiresAt: "2020-01-01T00:00:00.000Z", channels: ["web"], regions: ["vn"] }] }));
    expect(byKind(past, "Asset")[0]!.text).toContain("Rights expired: Old, until 2020-01-01");
  });

  it("does not link a version to an asset the space's library does not list", () => {
    const docs2 = spaceDocs(data({ assets: [] }));
    expect(byKind(docs2, "Artifact")[0]!.links.uses).toBeUndefined();
  });
});

describe("brand permission", () => {
  it("does not index a node of a brand space the reader is not in", () => {
    const declared = [
      { slug: assetSlug(A1), kind: "Asset", spaceId: SPACE, entityId: A1, links: {} },
      { slug: briefSlug("other"), kind: "Brief", spaceId: OTHER, entityId: "other", links: {} },
      { slug: angleSlug("other"), kind: "Angle", spaceId: OTHER, entityId: "other", links: {} },
    ];
    const index = indexDeclared(declared, [{ id: SPACE, slug: "northwind", name: "Northwind", chatId: 42 }]);
    expect(typedOf(nodeId("Asset", assetSlug(A1)), index)).toBe(nodeId("Asset", assetSlug(A1)));
    expect(typedOf(nodeId("Brief", briefSlug("other")), index)).toBeNull();
    expect(typedOf(nodeId("Angle", angleSlug("other")), index)).toBeNull();
  });
});

describe("a request to read a locked node", () => {
  const locked = (over: Partial<NodeDetail> = {}): NodeDetail => ({ id: nodeId("Research", "research-x"), kind: "Research", name: "", locked: true, level: "confidential", space: "northwind", attrs: [], links: [], thread: null, useIn: null, ...over });
  const fakeDb = () => {
    const rows: Record<string, unknown>[] = [];
    return { rows, db: { insert: () => ({ values: async (v: Record<string, unknown>) => void rows.push(v) }) } as never };
  };

  it("lands in the audit log under access", async () => {
    const { rows, db } = fakeDb();
    const out = await requestNodeAccess(db, { login: "linh", name: "Linh" }, locked(), "I need it for the pitch");
    expect(out).toEqual({ ok: true });
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ actorLogin: "linh", category: "access", action: "graph.node_access_requested", target: locked().id, result: "warn" });
    expect(rows[0]!.detail).toMatchObject({ kind: "Research", level: "confidential", reason: "I need it for the pitch" });
  });

  it("logs nothing for a node the reader can already read or one that does not exist", async () => {
    const { rows, db } = fakeDb();
    expect(await requestNodeAccess(db, { login: "linh", name: "Linh" }, locked({ locked: false, name: "Open" }), "")).toMatchObject({ ok: false, status: 409 });
    expect(await requestNodeAccess(db, { login: "linh", name: "Linh" }, null, "")).toMatchObject({ ok: false, status: 404 });
    expect(rows).toHaveLength(0);
  });
});

describe("use a node in a new thread", () => {
  it("seeds the brief box with the node's name and notes", () => {
    const seed = threadSeed({ kind: "Angle", name: "Angle: Autumn travel card", locked: false, attrs: [{ key: "notes", value: "No fee surprises." }] });
    expect(seed).toBe('Start from the angle "Angle: Autumn travel card".\nNo fee surprises.');
    expect(seedFrom(new URL(seedHref(seed!), "http://x").searchParams.get("seed") ?? "")).toBe(seed);
  });

  it("gives a locked node no seed", () => {
    expect(threadSeed({ kind: "Research", name: "Secret", locked: true, attrs: [{ key: "notes", value: "x" }] })).toBeNull();
  });

  it("cuts a long seed and reads only the first value of the parameter", () => {
    expect(seedFrom("a".repeat(5000))).toHaveLength(1500);
    expect(seedFrom(["one", "two"])).toBe("one");
    expect(seedFrom(undefined)).toBe("");
  });
});

describe("model release", () => {
  it("holds an image of people back until a release is on file", () => {
    expect(releaseGap("p.jpg", { showsPeople: true, modelRelease: null })).toMatch(/no model release/);
    expect(releaseGap("p.jpg", { showsPeople: true, modelRelease: "  " })).not.toBeNull();
    expect(releaseGap("p.jpg", { showsPeople: true, modelRelease: "release-2026-11.pdf" })).toBeNull();
    expect(releaseGap("p.jpg", { showsPeople: false, modelRelease: null })).toBeNull();
  });

  it("reads a consent form: a release only counts when people are shown", () => {
    expect(parseConsent({ showsPeople: true, modelRelease: " release.pdf " })).toEqual({ ok: true, consent: { showsPeople: true, modelRelease: "release.pdf" } });
    expect(parseConsent({ showsPeople: false, modelRelease: "release.pdf" })).toEqual({ ok: true, consent: { showsPeople: false, modelRelease: null } });
    expect(parseConsent({ modelRelease: "x" })).toMatchObject({ ok: false });
    expect(parseConsent(null)).toMatchObject({ ok: false });
  });

  it("lists the assets of the space that show people with no release", async () => {
    const rows = [
      { id: A1, name: "crowd.jpg", showsPeople: true, modelRelease: null },
      { id: V1, name: "ok.jpg", showsPeople: true, modelRelease: "r.pdf" },
    ];
    const db = { select: () => ({ from: () => ({ where: async () => rows }) }) } as never;
    expect(await releaseGaps(db, SPACE, [A1, V1])).toEqual([{ id: A1, name: "crowd.jpg", reason: "crowd.jpg shows people and has no model release on file" }]);
  });
});

describe("a multipart upload sends a failed part again, alone", () => {
  const file = (size: number) => ({ name: "v.mov", type: "video/quicktime", size, slice: (s: number, e: number) => new Blob([new Uint8Array(e - s)]) });

  function fakeStore(failures: Record<number, number>) {
    const puts: number[] = [];
    const calls: string[] = [];
    const left = { ...failures };
    const f = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith("https://store.test/")) {
        const n = Number(new URL(url).searchParams.get("partNumber"));
        puts.push(n);
        if ((left[n] ?? 0) > 0) {
          left[n]!--;
          return new Response(null, { status: 500 });
        }
        return new Response(null, { status: 200, headers: { ETag: `"e${n}"` } });
      }
      calls.push(url);
      const body = init?.body ? (JSON.parse(String(init.body)) as { partNumbers?: number[] }) : {};
      if (url.endsWith("/api/dam/uploads")) return Response.json({ assetId: "a1", partSize: 10, partCount: 3 });
      if (url.endsWith("/parts")) return Response.json({ parts: body.partNumbers!.map((partNumber) => ({ partNumber, url: `https://store.test/o?partNumber=${partNumber}` })) });
      return Response.json({});
    }) as unknown as typeof fetch;
    return { f, puts, calls };
  }

  it("resends only the part that failed and completes with every part", async () => {
    const { f, puts, calls } = fakeStore({ 2: 1 });
    await expect(uploadAsset("s", file(25), { fetch: f })).resolves.toBe("a1");
    expect(puts).toEqual([1, 2, 2, 3]);
    expect(calls.some((c) => c.endsWith("/complete"))).toBe(true);
    expect(calls.some((c) => c.endsWith("/abort"))).toBe(false);
  });

  it("aborts the upload when a part keeps failing", async () => {
    const { f, puts, calls } = fakeStore({ 2: 99 });
    await expect(uploadAsset("s", file(25), { fetch: f })).rejects.toThrow("part 2 failed");
    expect(puts.filter((n) => n === 2)).toHaveLength(PART_ATTEMPTS);
    expect(puts).not.toContain(3);
    expect(calls.some((c) => c.endsWith("/abort"))).toBe(true);
  });
});

describe("a Drive folder for every new campaign", () => {
  function fakeDb(existing: { id: string; campaignId: string }[], taken: string[]) {
    const inserted: { name: string; campaignId: string }[] = [];
    const db = {
      select: () => ({ from: () => ({ where: async () => existing.slice(0, 1) }) }),
      insert: () => ({
        values: (v: { name: string; campaignId: string }) => ({
          onConflictDoNothing: () => ({
            returning: async () => {
              if (taken.includes(v.name)) return [];
              inserted.push(v);
              return [{ id: `folder-${inserted.length}` }];
            },
          }),
        }),
      }),
    } as never;
    return { db, inserted };
  }
  const f = { spaceId: SPACE, campaignId: C1, title: "Autumn travel card", login: "linh" };

  it("makes a folder named after the campaign, linked to it", async () => {
    const { db, inserted } = fakeDb([], []);
    expect(await ensureCampaignFolder(db, f)).toEqual({ id: "folder-1" });
    expect(inserted).toEqual([expect.objectContaining({ name: "Autumn travel card", campaignId: C1 })]);
  });

  it("keeps the one it already made", async () => {
    const { db, inserted } = fakeDb([{ id: "old", campaignId: C1 }], []);
    expect(await ensureCampaignFolder(db, f)).toMatchObject({ id: "old" });
    expect(inserted).toHaveLength(0);
  });

  it("tells two campaigns of the same title apart", async () => {
    const { db, inserted } = fakeDb([], ["Autumn travel card"]);
    await ensureCampaignFolder(db, f);
    expect(inserted[0]!.name).toBe(`Autumn travel card (${C1.slice(0, 8)})`);
  });
});
