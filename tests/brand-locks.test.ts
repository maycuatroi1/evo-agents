import { describe, expect, it } from "vitest";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { connectorById } from "@/lib/connectors/registry";
import { governedCall, type CallInput, type CallRecord, type ConnectorStore, type ServiceDeps } from "@/lib/connectors/service";
import type { Inspection } from "@/lib/dlp";
import { checkBrain } from "@/lib/brain/check";
import { PASS_MARK } from "@/lib/create/flow";
import { runGates, type GateInput } from "@/lib/review/gates";
import { evaluateRules, lockedAssetHit, type BrandRule, type LockedAsset } from "@/lib/rules/model";
import { governedImageChecker, readImageAnswer } from "@/lib/rules/store";
import { fixtureRoute } from "./route-fixtures";

// Brand locks at the connector seam: a prompt or an input that carries a locked asset never leaves, and the image
// checks of the rules are governed calls that run Brand Guardian on the hub. An in-memory store, a fake hub, adapters
// that answer from a script; every key is an obviously fake string.

const approval = { by: "reviewer", at: "2026-10-01T00:00:00Z" };
const approved = (id: string): Governance => ({ ...blankGovernance(id), itApproval: approval, legalApproval: approval, regionApproval: connectorById(id)?.regionGate ? approval : null });

function memoryStore(opts: { keys?: string[]; governance?: Record<string, Governance> } = {}) {
  const calls: CallRecord[] = [];
  const store: ConnectorStore = {
    governance: async (c) => opts.governance?.[c] ?? blankGovernance(c),
    hasKey: async (c) => (opts.keys ?? []).includes(c),
    credentials: async (c) => ((opts.keys ?? []).includes(c) ? { apiKey: `fake-key-${c}` } : null),
    spaceEnabled: async () => true,
    route: async (slot) => fixtureRoute(slot),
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

const clean = "Open a Lumen account in minutes: apply now.";
const readyGates: GateInput = {
  filledSteps: ["context", "research", "empathy", "angle", "execute"],
  angleTotal: PASS_MARK,
  brain: checkBrain(clean, { banned: [], standards: [] }),
  dlp: { mode: "block", blocked: false, text: clean, findings: [] },
  formatsNeeded: ["kv"],
  formatsDelivered: ["kv"],
  openPins: 0,
};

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

  it("matches a name only when it is a file name, so a prompt that speaks of the logo goes out", () => {
    const named = { ...LOGO, name: "Brand logo", objectKey: "spaces/northwind/assets/x1" };
    expect(lockedAssetHit("Put the brand logo top right", undefined, undefined, [named])).toBeNull();
    expect(lockedAssetHit("Logo Master", undefined, undefined, [LOGO])).toBeNull();
    expect(lockedAssetHit("trace northwind-logo-master.svg", undefined, undefined, [LOGO])).toBe(LOGO);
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
  const checks = rule.checks as Extract<BrandRule["checks"][number], { kind: "image" }>[];
  const version = { id: "v-1", campaignId: "campaign-1", format: "kv", body: null, note: null, assetId: "asset-9" };

  /** A hub that inspects, and starts Brand Guardian's task runs (the space's profile is not made yet: 404, then the
   * project's default). */
  function guardianHub() {
    const runs: { path: string; body: Record<string, unknown> }[] = [];
    const hub = async (path: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      if (path.endsWith("/dlp/inspect")) return Response.json({ mode: "redact", blocked: false, text: body.text as string, findings: [] } satisfies Inspection);
      if (path.endsWith("/task-runs")) {
        runs.push({ path, body });
        return body.profile ? new Response(null, { status: 404 }) : Response.json({ task_id: 77, state: "queued" });
      }
      throw new Error(`unexpected hub call ${path}`);
    };
    return { hub, runs };
  }
  const checker = (deps: ServiceDeps) =>
    governedImageChecker(deps, { spaceId: "space-1", spaceSlug: "northwind", hubProject: "lumen-demo", login: "designer", memberId: "member-1", imageUrl: async (id) => `https://media.lumenops.example/${id}.png` });

  it("runs Brand Guardian on the hub with the version's image, never an image model, and ingests nothing", async () => {
    const { store, calls } = memoryStore({ keys: ["firefly"], governance: { firefly: approved("firefly") } });
    const fire = scripted(image());
    const ingested: unknown[] = [];
    const { hub, runs } = guardianHub();
    const deps = { ...depsOf(store, { firefly: fire.adapter }, [], hub), ingest: async (o: unknown[]) => (ingested.push(...o), []) };
    const started = await checker(deps)(rule, checks, version);
    expect(started).toEqual({ callId: "call-1", taskId: "77", detail: null });
    expect(fire.seen).toHaveLength(0);
    expect(ingested).toHaveLength(0);
    expect(runs.at(-1)?.body).toMatchObject({ task: expect.stringContaining("Answer PASS"), input: { rule: "rule-safe", version: "v-1", image_url: "https://media.lumenops.example/asset-9.png" } });
    expect(calls).toMatchObject([{ slot: "brand_guardian.brain", connector: "hub", status: "pending", mode: "live", costUsd: 0, campaignId: "campaign-1" }]);
  });

  it("refuses a check whose version image is a locked asset: the master never goes out to Brand Guardian", async () => {
    const { store } = memoryStore();
    const { hub, runs } = guardianHub();
    const started = await checker(depsOf(store, {}, [LOGO], hub))(rule, checks, { ...version, assetId: LOGO.id });
    expect(started).toMatchObject({ taskId: null, detail: expect.stringContaining('the brand lock "Northwind logo"') });
    expect(runs).toEqual([]);
    // Another image of the version goes out as before.
    expect(await checker(depsOf(memoryStore().store, {}, [LOGO], guardianHub().hub))(rule, checks, version)).toMatchObject({ taskId: "77" });
  });

  it("passes the brand lock and DLP steps first: a check the DLP policy blocks starts nothing", async () => {
    const { store } = memoryStore();
    const runs: string[] = [];
    const hub = async (path: string, init: RequestInit) => {
      if (path.endsWith("/dlp/inspect")) return Response.json({ mode: "block", blocked: true, text: String(JSON.parse(String(init.body)).text), findings: [{ kind: "national_id", count: 1 }] } satisfies Inspection);
      runs.push(path);
      return Response.json({ task_id: 1, state: "queued" });
    };
    expect(await checker(depsOf(store, {}, [], hub))(rule, checks, version)).toMatchObject({ taskId: null, detail: "blocked by the DLP policy" });
    expect(runs).toEqual([]);
  });

  it("reads Brand Guardian's words: FAIL is the rule's outcome, PASS passes, no words is no verdict", () => {
    expect(readImageAnswer(rule, "FAIL: the headline touches the top edge")).toEqual({ outcome: "block", detail: "FAIL: the headline touches the top edge" });
    expect(readImageAnswer({ ...rule, onViolation: "warn" }, "FAIL").outcome).toBe("warn");
    expect(readImageAnswer(rule, "PASS").outcome).toBe("pass");
    expect(readImageAnswer(rule, "").outcome).toBe("unchecked");
    expect(readImageAnswer(rule, "maybe").outcome).toBe("unchecked");
  });

  it("holds the version when a live image model answers {status: ok, text: null}: unchecked fails the banned gate, naming the rule", async () => {
    // The live shape of an image model's answer: a finished call with a file and no words.
    const { store } = memoryStore({ keys: ["firefly"], governance: { firefly: approved("firefly") } });
    const live = await governedCall(depsOf(store, { firefly: scripted(image()).adapter }, []), call());
    expect(live).toMatchObject({ status: "ok", text: null });
    const verdict = { ruleId: rule.id, versionId: version.id, ...readImageAnswer(rule, live.status === "ok" ? live.text : null) };
    expect(verdict.outcome).toBe("unchecked");
    const violations = evaluateRules([rule], [version], [verdict]);
    expect(violations).toMatchObject([{ ruleId: "rule-safe", onViolation: "block", unchecked: true, detail: expect.stringContaining("not checked yet") }]);
    const banned = runGates({ ...readyGates, brandViolations: violations }).find((g) => g.key === "banned")!;
    expect(banned).toMatchObject({ passed: false, detail: expect.stringContaining('rule "Safe area 64 px"') });
    // No verdict kept at all (a view, before anyone asked) holds it the same way; a warning rule only warns.
    expect(evaluateRules([rule], [version], [])[0]).toMatchObject({ onViolation: "block", unchecked: true });
    expect(evaluateRules([{ ...rule, onViolation: "warn" }], [version], [])[0]).toMatchObject({ onViolation: "warn" });
    expect(evaluateRules([rule], [version], [{ ...verdict, outcome: "pass", detail: null }])).toEqual([]);
  });
});
