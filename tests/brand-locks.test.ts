import { describe, expect, it } from "vitest";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { connectorById, defaultRoute } from "@/lib/connectors/registry";
import { governedCall, type CallInput, type CallRecord, type ConnectorStore, type ServiceDeps } from "@/lib/connectors/service";
import type { Inspection } from "@/lib/dlp";
import { lockedAssetHit, type BrandRule, type LockedAsset } from "@/lib/rules/model";
import { governedImageChecker, readImageAnswer } from "@/lib/rules/store";

// Brand locks at the connector seam: a prompt or an input that carries a locked asset never leaves, and the image
// checks of the rules are governed calls like any other. An in-memory store, a fake hub that answers only the DLP
// inspection, adapters that answer from a script; every key is an obviously fake string.

const approval = { by: "reviewer", at: "2026-10-01T00:00:00Z" };
const approved = (id: string): Governance => ({ ...blankGovernance(id), itApproval: approval, legalApproval: approval, regionApproval: connectorById(id)?.regionGate ? approval : null });

function memoryStore(opts: { keys?: string[]; governance?: Record<string, Governance> } = {}) {
  const calls: CallRecord[] = [];
  const store: ConnectorStore = {
    governance: async (c) => opts.governance?.[c] ?? blankGovernance(c),
    hasKey: async (c) => (opts.keys ?? []).includes(c),
    credentials: async (c) => ((opts.keys ?? []).includes(c) ? { apiKey: `fake-key-${c}` } : null),
    spaceEnabled: async () => true,
    route: async (slot) => defaultRoute(slot),
    connectorSpent: async () => 0,
    slotSpent: async () => 0,
    record: async (call) => {
      calls.push(call);
      return `call-${calls.length}`;
    },
    enqueue: async () => ({ jobId: "job-1", webhookUrl: null }),
    started: async () => {},
    settle: async () => true,
  };
  return { store, calls };
}

function fakeHub() {
  const seen: string[] = [];
  const hub = async (path: string, init: RequestInit) => {
    seen.push(path);
    if (!path.endsWith("/dlp/inspect")) throw new Error(`unexpected hub call ${path}`);
    const text = (JSON.parse(String(init.body)) as { text: string }).text;
    return Response.json({ mode: "redact", blocked: false, text, findings: [] } satisfies Inspection);
  };
  return { hub, seen };
}

function scripted(...steps: Step[]) {
  const seen: { prompt: string; imageUrl?: string }[] = [];
  const adapter: Adapter = {
    id: "firefly",
    async submit(req) {
      seen.push({ prompt: req.prompt, imageUrl: req.imageUrl });
      const s = steps.shift();
      if (!s) throw new Error("no scripted step");
      return s;
    },
    webhook: () => null,
  };
  return { adapter, seen };
}

const LOGO: LockedAsset = { id: "6f1c2a7e-0b0c-4c8e-9d61-2f3b4c5d6e7f", objectKey: "spaces/northwind/assets/northwind-logo-master.svg", name: "northwind-logo-master.svg", ruleId: "rule-logo", ruleTitle: "Northwind logo" };

function depsOf(store: ConnectorStore, adapters: Record<string, Adapter>, locked: LockedAsset[], hub = fakeHub().hub) {
  const deps: ServiceDeps = {
    store,
    hub,
    http: (async () => {
      throw new Error("no network in tests");
    }) as typeof fetch,
    adapters,
    ingest: async (outputs) => outputs.map((_, i) => `asset-${i + 1}`),
    emit: async () => {},
    lockedAssets: async () => locked,
    now: () => new Date("2026-11-15T10:00:00Z"),
  };
  return deps;
}

const call = (extra: Partial<CallInput> = {}): CallInput => ({
  slot: "visual.key_visual",
  spaceId: "space-1",
  hubProject: "lumen-demo",
  campaignId: "campaign-1",
  prompt: "a lantern festival key visual, warm light",
  level: "internal",
  login: "designer",
  memberId: "member-1",
  ...extra,
});

const image = (): Step => ({ state: "done", outputs: [{ kind: "bytes", bytes: new Uint8Array([1]), contentType: "image/png" }], usage: { units: 1, costUsd: 0.04 } });

describe("governedCall and brand locks", () => {
  const live = () => memoryStore({ keys: ["firefly"], governance: { firefly: approved("firefly") } });

  it("refuses a prompt that names a locked asset before the DLP inspection or any connector", async () => {
    const { store, calls } = live();
    const fire = scripted(image());
    const { hub, seen } = fakeHub();
    const r = await governedCall(depsOf(store, { firefly: fire.adapter }, [LOGO], hub), call({ prompt: "redraw Northwind-Logo-Master.svg in neon" }));
    expect(r).toMatchObject({ status: "refused", message: expect.stringContaining('the brand lock "Northwind logo"') });
    expect(seen).toEqual([]);
    expect(fire.seen).toHaveLength(0);
    expect(calls).toMatchObject([{ status: "refused", reason: "locked_asset", connector: "firefly", excerpt: null, costUsd: 0 }]);
  });

  it("refuses an input image that is a locked asset", async () => {
    const { store, calls } = live();
    const fire = scripted(image());
    const r = await governedCall(depsOf(store, { firefly: fire.adapter }, [LOGO]), call({ request: { imageUrl: `https://media.lumenops.example/${LOGO.objectKey}?X-Amz-Signature=fake` } }));
    expect(r.status).toBe("refused");
    expect(fire.seen).toHaveLength(0);
    expect(calls[0]?.reason).toBe("locked_asset");
  });

  it("refuses a locked asset among the call's input assets, and its id in the prompt", async () => {
    const { store } = live();
    const fire = scripted(image());
    const deps = depsOf(store, { firefly: fire.adapter }, [LOGO]);
    expect((await governedCall(deps, call({ inputAssetIds: ["11111111-2222-4333-8444-555555555555", LOGO.id] }))).status).toBe("refused");
    expect((await governedCall(deps, call({ prompt: `use asset ${LOGO.id.toUpperCase()} as the base` }))).status).toBe("refused");
    expect(fire.seen).toHaveLength(0);
  });

  it("lets a call through that carries no locked asset, and when no lock is active", async () => {
    const { store } = live();
    const fire = scripted(image(), image());
    expect((await governedCall(depsOf(store, { firefly: fire.adapter }, [LOGO]), call({ prompt: "a logo-free lantern scene" }))).status).toBe("ok");
    // A draft lock is not in the active list the store gives, so the same prompt that names the file goes out.
    expect((await governedCall(depsOf(store, { firefly: fire.adapter }, []), call({ prompt: "redraw northwind-logo-master.svg" }))).status).toBe("ok");
    expect(fire.seen).toHaveLength(2);
  });

  it("matches a name only when it is long enough to mean that file", () => {
    const short = { ...LOGO, name: "a.png", objectKey: "spaces/northwind/assets/x1" };
    expect(lockedAssetHit("a.png of a lantern", undefined, undefined, [short])).toBeNull();
    expect(lockedAssetHit("Logo Master", undefined, undefined, [LOGO])).toBeNull();
  });
});

describe("image checks through governedCall", () => {
  const rule: BrandRule = {
    id: "rule-safe",
    kind: "rule",
    subtype: "safe_area",
    title: "Safe area 64 px",
    text: "Chữ và logo cách mép 64 px",
    scope: ["all"],
    onViolation: "block",
    status: "active",
    checks: [{ kind: "image", label: "Text and logo inside the safe area", question: "Do the text and the logo stay inside the safe area?" }],
    assetIds: [],
  };
  const check = rule.checks[0] as Extract<BrandRule["checks"][number], { kind: "image" }>;
  const version = { id: "v-1", campaignId: "campaign-1", format: "kv", body: null, note: null, assetId: "asset-9" };
  const ctx = (deps: ServiceDeps) =>
    governedImageChecker(deps, { spaceId: "space-1", hubProject: "lumen-demo", login: "designer", memberId: "member-1", target: { connector: "firefly", model: "image4_standard" }, imageUrl: async (id) => `https://media.lumenops.example/${id}.png` });

  it("asks as Brand Guardian's task, with the version's image, and records the call", async () => {
    const { store, calls } = memoryStore();
    const { hub, seen } = fakeHub();
    const verdict = await ctx(depsOf(store, {}, [], hub))(rule, check, version);
    expect(verdict).toMatchObject({ ruleId: "rule-safe", versionId: "v-1", outcome: "pass", detail: expect.stringContaining("sandbox"), callId: "call-1" });
    expect(seen).toEqual(["/v1/projects/lumen-demo/dlp/inspect"]);
    expect(calls).toMatchObject([{ slot: "brand_guardian.brain", connector: "firefly", status: "sandbox", campaignId: "campaign-1" }]);
  });

  it("sends the image to a live model and leaves the check unchecked when no verdict comes back", async () => {
    const { store } = memoryStore({ keys: ["firefly"], governance: { firefly: approved("firefly") } });
    const fire = scripted(image());
    const verdict = await ctx(depsOf(store, { firefly: fire.adapter }, []))(rule, check, version);
    expect(fire.seen[0]).toMatchObject({ imageUrl: "https://media.lumenops.example/asset-9.png", prompt: expect.stringContaining("Answer PASS or FAIL") });
    expect(verdict.outcome).toBe("unchecked");
  });

  it("reads a FAIL as the rule's outcome and a refusal as unchecked", () => {
    const base = { callId: "c", jobId: null, target: { connector: "firefly", model: "m" }, mode: "live" as const, inspection: { mode: "redact" as const, blocked: false, text: "", findings: [] }, assetIds: [], url: null, costUsd: 0, fallbackFrom: null, skipped: [] };
    expect(readImageAnswer(rule, { ...base, status: "ok", text: "FAIL: the headline touches the top edge" })).toEqual({ outcome: "block", detail: "FAIL: the headline touches the top edge" });
    expect(readImageAnswer({ ...rule, onViolation: "warn" }, { ...base, status: "ok", text: "FAIL" }).outcome).toBe("warn");
    expect(readImageAnswer(rule, { ...base, status: "ok", text: "PASS" }).outcome).toBe("pass");
    expect(readImageAnswer(rule, { status: "refused", inspection: null, skipped: [], callId: null, message: "no model is routed for this task" })).toEqual({ outcome: "unchecked", detail: "no model is routed for this task" });
  });
});
