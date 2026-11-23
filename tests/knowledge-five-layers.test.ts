import { describe, expect, it } from "vitest";
import { checkBrain, occurrences } from "@/lib/brain/check";
import { BrainInput, brainHash, parseBrain, planSync, renderBrain, type Brain } from "@/lib/brain/document";
import { syncBrain } from "@/lib/brain/sync";
import type { HubCall } from "@/lib/dlp";

const brain: Brain = {
  name: "Lumen Bank",
  layers: [1, 2, 3, 4, 5].map((layer) => ({ layer, title: `Layer title ${layer}`, body: `Body of layer ${layer}.\n- a point` })),
  banned: [{ term: "guaranteed returns", reason: "regulated claim" }, { term: "an toàn tuyệt đối" }],
  standards: [
    { code: "cta", label: "Names its call to action", kind: "requires", value: "apply now" },
    { code: "short", label: "At most 12 words", kind: "max_words", value: "12" },
  ],
};

describe("layer 2: banned words", () => {
  it("finds a banned term whole-word, folding case and accents", () => {
    expect(occurrences("Guaranteed  RETURNS today", "guaranteed returns")).toBe(1);
    expect(occurrences("Gói vay AN TOAN TUYET DOI", "an toàn tuyệt đối")).toBe(1);
    expect(occurrences("unguaranteed returns", "guaranteed returns")).toBe(0);
  });

  it("fails the check with each hit and its reason, and passes clean text", () => {
    const bad = checkBrain("Guaranteed returns: apply now", brain);
    expect(bad.passed).toBe(false);
    expect(bad.banned).toEqual([{ term: "guaranteed returns", reason: "regulated claim", count: 1 }]);
    expect(checkBrain("Open an account in minutes: apply now", brain).passed).toBe(true);
  });
});

describe("layer 5: leadership standards", () => {
  it("checks requires and word limits", () => {
    const out = checkBrain("A long sentence that goes on and on and never names the action at all", brain);
    expect(out.standards.map((s) => [s.code, s.passed])).toEqual([
      ["cta", false],
      ["short", false],
    ]);
  });
});

describe("the brain document", () => {
  it("renders and parses back to the same brain", () => {
    const back = parseBrain(renderBrain(brain));
    expect(back.layers).toEqual(brain.layers);
    expect(back.banned).toEqual(expect.arrayContaining(brain.banned));
    expect(back.standards).toEqual(expect.arrayContaining(brain.standards));
    expect(brainHash(back)).toBe(brainHash(brain));
  });

  it("refuses a layer body with a heading the document uses", () => {
    const layers = brain.layers.map((l) => (l.layer === 3 ? { ...l, body: "## Banned terms" } : l));
    expect(BrainInput.safeParse({ layers, banned: [], standards: [] }).success).toBe(false);
    expect(BrainInput.safeParse({ layers: brain.layers, banned: brain.banned, standards: brain.standards }).success).toBe(true);
  });

  it("plans the two-way sync from what changed on each side", () => {
    const h = brainHash(brain);
    expect(planSync({ syncedHash: null, syncedVersion: null }, h, null)).toBe("push");
    expect(planSync({ syncedHash: "old", syncedVersion: 3 }, h, { version: 3, hash: h })).toBe("none");
    expect(planSync({ syncedHash: h, syncedVersion: 3 }, h, { version: 4, hash: "x" })).toBe("pull");
    expect(planSync({ syncedHash: "old", syncedVersion: 3 }, h, { version: 3, hash: "x" })).toBe("push");
    expect(planSync({ syncedHash: "old", syncedVersion: 3 }, h, { version: 4, hash: "x" })).toBe("conflict");
  });
});

function fakeHub(answers: Record<string, () => Response>, calls: { method: string; body?: unknown }[]): HubCall {
  return async (_path, init) => {
    const method = init.method ?? "GET";
    calls.push({ method, body: init.body ? JSON.parse(String(init.body)) : undefined });
    return answers[method]!();
  };
}
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("sync with the knowledge graph through the hub's docs", () => {
  it("creates the document with base_version 0 when the hub has none", async () => {
    const calls: { method: string; body?: unknown }[] = [];
    const hub = fakeHub({ GET: () => json(404, {}), PUT: () => json(200, { version: 1 }) }, calls);
    const out = await syncBrain(hub, "lumen-studio", "lumen", brain, { syncedHash: null, syncedVersion: null });
    expect(out).toMatchObject({ action: "push", version: 1 });
    expect(calls[1]).toMatchObject({ method: "PUT", body: { base_version: 0, body: renderBrain(brain) } });
  });

  it("pulls an edit made on the hub", async () => {
    const edited = { ...brain, banned: [...brain.banned, { term: "risk free" }] };
    const hub = fakeHub({ GET: () => json(200, { latest_version: 5, shown: { body: renderBrain(edited) } }) }, []);
    const out = await syncBrain(hub, "lumen-studio", "lumen", brain, { syncedHash: brainHash(brain), syncedVersion: 4 });
    expect(out.action).toBe("pull");
    if (out.action === "pull") expect(out.brain.banned.map((b) => b.term)).toContain("risk free");
  });

  it("reports a conflict, and the side the admin names wins", async () => {
    const edited = { ...brain, banned: [] };
    const answers = { GET: () => json(200, { latest_version: 5, shown: { body: renderBrain(edited) } }), PUT: () => json(200, { version: 6 }) };
    const state = { syncedHash: "older", syncedVersion: 4 };
    expect((await syncBrain(fakeHub(answers, []), "p", "lumen", brain, state)).action).toBe("conflict");
    expect((await syncBrain(fakeHub(answers, []), "p", "lumen", brain, state, "hub")).action).toBe("pull");
    const calls: { method: string; body?: unknown }[] = [];
    expect(await syncBrain(fakeHub(answers, calls), "p", "lumen", brain, state, "workspace")).toMatchObject({ action: "push", version: 6 });
    expect(calls[1]).toMatchObject({ body: { base_version: 5 } });
  });

  it("names the route when the hub refuses the session", async () => {
    const hub = fakeHub({ GET: () => json(404, {}), PUT: () => json(403, {}) }, []);
    const out = await syncBrain(hub, "p", "lumen", brain, { syncedHash: null, syncedVersion: null });
    expect(out).toMatchObject({ action: "unavailable", status: 403, route: "PUT /v1/x/docs/{project}/documents/{slug}" });
  });
});
