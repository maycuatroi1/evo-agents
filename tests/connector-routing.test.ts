import type { AGUIEvent } from "@ag-ui/core";
import { describe, expect, it } from "vitest";
import type { Inspection } from "@/lib/dlp";
import type { CrewMember } from "@/lib/crew/profiles";
import { crewOf } from "@/lib/crew/profiles";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { languageVerdict } from "@/lib/connectors/language";
import { connectorById, defaultRoute, type Route } from "@/lib/connectors/registry";
import { applyCrewModels, choose, crewModels, routeProblem, routesWith } from "@/lib/connectors/routing";
import { governedCall, type CallInput, type CallRecord, type ConnectorStore, type JobInput, type ServiceDeps } from "@/lib/connectors/service";
import { fixtureRoute } from "./route-fixtures";

// The Routing table and the governed call, against an in-memory store, a fake hub that answers the DLP inspection,
// and adapters that answer from a script. Nothing leaves the process; every key is an obviously fake string.

const approval = { by: "reviewer", at: "2026-10-01T00:00:00Z" };
const approved = (id: string, extra: Partial<Governance> = {}): Governance => ({
  ...blankGovernance(id),
  itApproval: approval,
  legalApproval: approval,
  regionApproval: connectorById(id)?.regionGate ? approval : null,
  ...extra,
});

describe("routeProblem", () => {
  const base: Route = { slot: "visual.key_visual", primary: { connector: "firefly", model: "image4_standard" }, fallback: { connector: "gptimage", model: "gpt-image-2" }, maxLevel: "internal", monthlyCapUsd: 800 };
  it("accepts a route whose models make the slot's capability", () => {
    expect(routeProblem(base)).toBeNull();
    expect(routeProblem({ ...base, fallback: { connector: "fal", model: "fal-ai/flux/dev" } })).toBeNull();
    expect(routeProblem({ slot: "lead.plan", primary: { connector: "claude", model: "cc/claude-sonnet-4-5" }, fallback: null, maxLevel: "customer", monthlyCapUsd: null })).toBeNull();
  });
  it("names what is wrong", () => {
    expect(routeProblem({ ...base, slot: "nope" })).toBe("no such task");
    expect(routeProblem({ ...base, primary: { connector: "midway", model: "x" } })).toBe("the primary connector is unknown");
    expect(routeProblem({ ...base, fallback: { connector: "veo", model: "veo-3.0-generate-001" } })).toBe("the fallback model does not make image");
    expect(routeProblem({ ...base, primary: { connector: "openai", model: "oa/gpt-5" } })).toBe("the primary model does not make image");
    expect(routeProblem({ ...base, primary: null })).toBe("a fallback needs a primary");
    expect(routeProblem({ ...base, fallback: base.primary })).toBe("the fallback is the primary");
    expect(routeProblem({ ...base, monthlyCapUsd: -1 })).toBe("the cap must be zero or more");
  });
});

describe("choose", () => {
  const route = fixtureRoute("visual.key_visual");
  it("takes the primary when the gate lets it through", () => {
    const r = choose(route, () => ({ ok: true, mode: "live" }));
    expect(r.choice).toEqual({ target: route.primary, mode: "live", fallbackFrom: null });
  });
  it("falls back with the primary's reason", () => {
    const r = choose(route, (t) => (t.connector === "firefly" ? { ok: false, reason: "connector_cap", message: "cap" } : { ok: true, mode: "sandbox" }));
    expect(r.choice?.target).toEqual(route.fallback);
    expect(r.choice?.fallbackFrom).toMatchObject({ reason: "connector_cap" });
  });
  it("answers null with every reason when neither may run", () => {
    const r = choose(route, () => ({ ok: false, reason: "not_approved", message: "no" }));
    expect(r.choice).toBeNull();
    expect(r.skipped).toHaveLength(2);
  });
  it("fills every slot with the saved route or the default", () => {
    const saved: Route = { ...defaultRoute("lead.plan"), primary: { connector: "openai", model: "oa/gpt-5" } };
    const all = routesWith([saved]);
    expect(all.find((r) => r.slot === "lead.plan")).toEqual(saved);
    expect(all.find((r) => r.slot === "visual.key_visual")).toEqual(defaultRoute("visual.key_visual"));
  });
});

describe("crewModels and applyCrewModels", () => {
  const routes: Route[] = routesWith([
    { slot: "lead.plan", primary: { connector: "claude", model: "cc/claude-sonnet-4-5" }, fallback: { connector: "openai", model: "oa/gpt-5" }, maxLevel: "internal", monthlyCapUsd: 50 },
    { slot: "copywriter.copy", primary: { connector: "deepseek", model: "ds/deepseek-chat" }, fallback: { connector: "openai", model: "oa/gpt-5-mini" }, maxLevel: "internal", monthlyCapUsd: null },
    { slot: "compliance.review", primary: { connector: "claude", model: "cc/claude-opus-4-1" }, fallback: null, maxLevel: "customer", monthlyCapUsd: 10 },
    { slot: "graph.answer", primary: { connector: "openai", model: "oa/gpt-5" }, fallback: null, maxLevel: "internal", monthlyCapUsd: null },
  ]);

  const picked = crewModels(routes, (t, route) => {
    if (t.connector === "deepseek") return { ok: false, reason: "not_approved", message: "DeepSeek is not approved yet (region)" };
    if (route.slot === "compliance.review") return { ok: false, reason: "agent_cap", message: "cap" };
    return { ok: true, mode: "live" };
  });

  it("lists each crew role's runnable models, primary first", () => {
    expect(picked.lead.models).toEqual(["cc/claude-sonnet-4-5", "oa/gpt-5"]);
    expect(picked.copywriter.models).toEqual(["oa/gpt-5-mini"]);
    expect(picked.copywriter.skipped).toMatchObject([{ reason: "not_approved", target: { connector: "deepseek" } }]);
  });

  it("keeps a model past its cap only when nothing else runs", () => {
    expect(picked.compliance.models).toEqual(["cc/claude-opus-4-1"]);
    expect(picked.compliance.skipped[0]?.reason).toBe("agent_cap");
  });

  it("leaves out agents that are not crew roles and roles with no route", () => {
    expect(Object.keys(picked).sort()).toEqual(["brand_guardian", "compliance", "copywriter", "lead", "producer", "visual"]);
    expect(picked.visual.models).toEqual([]);
  });

  it("writes the picked models into the crew's model allowlist and keeps the rest", () => {
    const crew: CrewMember[] = crewOf({ slug: "demo", name: "Demo" });
    const { crew: next, blocked } = applyCrewModels(crew, picked);
    expect(blocked).toEqual([]);
    const lead = next.find((m) => m.role === "lead")!;
    expect(lead.permissions.model).toEqual({ mode: "allowlist", allow: ["cc/claude-sonnet-4-5", "oa/gpt-5"] });
    expect(lead.permissions.tool).toEqual(crew.find((m) => m.role === "lead")!.permissions.tool);
    expect(next.find((m) => m.role === "visual")).toBe(crew.find((m) => m.role === "visual"));
  });

  it("lets each profile lease the provider accounts of its models, and only those", () => {
    const crew: CrewMember[] = crewOf({ slug: "demo", name: "Demo" });
    const served: Record<string, string[]> = { "cc/claude-sonnet-4-5": ["claude-team"], "oa/gpt-5": ["openai-a", "claude-team"] };
    const { crew: next } = applyCrewModels(crew, picked, (m) => served[m] ?? []);
    expect(next.find((m) => m.role === "lead")!.permissions.credential).toEqual({ mode: "allowlist", allow: ["claude-team", "openai-a"] });
    expect(crewOf({ slug: "demo", name: "Demo" })[0]!.permissions.credential).toEqual({ mode: "allowlist", allow: [] });
  });
});

describe("applyCrewModels after a governance change", () => {
  const route: Route = { slot: "lead.plan", primary: { connector: "openai", model: "oa/gpt-5" }, fallback: null, maxLevel: "internal", monthlyCapUsd: null };
  const routes = routesWith([route]);
  const ok = () => ({ ok: true as const, mode: "live" as const });
  const revoked = (t: { model: string }) => (t.model === "oa/gpt-5" ? { ok: false as const, reason: "not_approved" as const, message: "OpenAI is not approved (IT security)" } : ok());

  it("takes a revoked model out of a routed role and reports the role, not a plain sync", () => {
    const crew = crewOf({ slug: "demo", name: "Demo" });
    const first = applyCrewModels(crew, crewModels(routes, ok));
    expect(first.crew.find((m) => m.role === "lead")!.permissions.model).toEqual({ mode: "allowlist", allow: ["oa/gpt-5"] });
    // The approval is taken back: the second apply must not keep the old allowlist.
    const picked = crewModels(routes, revoked);
    expect(picked.lead).toMatchObject({ routed: true, models: [] });
    const second = applyCrewModels(first.crew, picked);
    expect(second.crew.find((m) => m.role === "lead")!.permissions.model).toEqual({ mode: "allowlist", allow: [] });
    expect(second.blocked).toEqual([{ role: "lead", handle: "demo-lead", message: "OpenAI is not approved (IT security)" }]);
  });

  it("tells a role with no route from a role whose routes are all refused", () => {
    const none = crewModels(routesWith([]), ok);
    expect(none.lead).toMatchObject({ routed: false, models: [] });
    const crew = crewOf({ slug: "demo", name: "Demo" });
    expect(applyCrewModels(crew, none)).toEqual({ crew, blocked: [] });
  });

  it("strips a refused model from the own allowlist of a role with no route", () => {
    const crew = crewOf({ slug: "demo", name: "Demo" }).map((m) =>
      m.role === "copywriter" ? { ...m, permissions: { ...m.permissions, model: { mode: "allowlist" as const, allow: ["oa/gpt-5", "ds/deepseek-chat"] } } } : m,
    );
    const { crew: next, blocked } = applyCrewModels(crew, crewModels(routes, revoked));
    expect(next.find((m) => m.role === "copywriter")!.permissions.model).toEqual({ mode: "allowlist", allow: ["ds/deepseek-chat"] });
    expect(blocked.map((b) => b.role)).toEqual(["lead"]);
  });

  it("keeps a model past its cap: still runnable", () => {
    const capped = () => ({ ok: false as const, reason: "agent_cap" as const, message: "cap" });
    const { crew: next, blocked } = applyCrewModels(crewOf({ slug: "demo", name: "Demo" }), crewModels(routes, capped));
    expect(next.find((m) => m.role === "lead")!.permissions.model).toEqual({ mode: "allowlist", allow: ["oa/gpt-5"] });
    expect(blocked).toEqual([]);
  });
});

// An in-memory ConnectorStore: what the service reads and writes, nothing else.
function memoryStore(opts: { governance?: Record<string, Governance>; keys?: string[]; spaces?: Record<string, boolean>; routes?: Route[]; spent?: Record<string, number>; slotSpent?: Record<string, number> } = {}) {
  const calls: CallRecord[] = [];
  const jobs: { job: JobInput; webhook: boolean; handle?: string }[] = [];
  const settled: { callId: string; jobId: string; status: string }[] = [];
  const store: ConnectorStore = {
    governance: async (c) => opts.governance?.[c] ?? blankGovernance(c),
    hasKey: async (c) => (opts.keys ?? []).includes(c),
    credentials: async (c) => ((opts.keys ?? []).includes(c) ? { apiKey: `fake-key-${c}` } : null),
    spaceEnabled: async (c) => opts.spaces?.[c] ?? true,
    route: async (slot) => opts.routes?.find((r) => r.slot === slot) ?? fixtureRoute(slot),
    connectorSpent: async (c) => opts.spent?.[c] ?? 0,
    slotSpent: async (s) => opts.slotSpent?.[s] ?? 0,
    record: async (call) => {
      calls.push(call);
      return `call-${calls.length}`;
    },
    enqueue: async (job, webhook) => {
      jobs.push({ job, webhook });
      return { jobId: `job-${jobs.length}`, webhookUrl: webhook ? `https://app.example.com/api/webhooks/connectors/job-${jobs.length}?token=fake-token-abcdefgh` : null };
    },
    started: async (jobId, handle) => {
      const j = jobs[Number(jobId.split("-")[1]) - 1];
      if (j) j.handle = handle;
    },
    settle: async (callId, jobId, end) => {
      settled.push({ callId, jobId, status: end.status });
      return true;
    },
  };
  return { store, calls, jobs, settled };
}

const clean = (text: string): Inspection => ({ mode: "redact", blocked: false, text, findings: [] });

function fakeHub(answer: (text: string) => object) {
  const seen: string[] = [];
  const hub = async (path: string, init: RequestInit) => {
    seen.push(path);
    if (!path.endsWith("/dlp/inspect")) throw new Error(`unexpected hub call ${path}`);
    return Response.json(answer((JSON.parse(String(init.body)) as { text: string }).text));
  };
  return { hub, seen };
}

function scripted(id: string, ...steps: Step[]) {
  const seen: { model: string; prompt: string; webhookUrl?: string; credentials: Record<string, string> }[] = [];
  const adapter: Adapter = {
    id: id as Adapter["id"],
    async submit(req, ctx) {
      seen.push({ model: req.model, prompt: req.prompt, webhookUrl: req.webhookUrl, credentials: ctx.credentials });
      const s = steps.shift();
      if (!s) throw new Error("no scripted step");
      return s;
    },
    webhook: () => null,
  };
  return { adapter, seen };
}

function depsOf(store: ConnectorStore, adapters: Record<string, Adapter>, hub = fakeHub(clean).hub) {
  const events: { campaign: string; events: AGUIEvent[] }[] = [];
  const ingested: number[] = [];
  const deps: ServiceDeps = {
    store,
    hub,
    http: (async () => {
      throw new Error("no network in tests");
    }) as typeof fetch,
    adapters,
    ingest: async (outputs) => {
      ingested.push(outputs.length);
      return outputs.map((_, i) => `asset-${i + 1}`);
    },
    emit: async (campaign, evs) => {
      events.push({ campaign, events: evs });
    },
    now: () => new Date("2026-11-15T10:00:00Z"),
  };
  return { deps, events, ingested };
}

const call = (extra: Partial<CallInput> = {}): CallInput => ({
  slot: "visual.key_visual",
  spaceId: "space-1",
  hubProject: "demo-project",
  campaignId: "campaign-1",
  prompt: "a lantern at dusk for customer CIF 12345",
  level: "internal",
  login: "admin",
  memberId: "member-1",
  ...extra,
});

const image = (): Step => ({ state: "done", outputs: [{ kind: "bytes", bytes: new Uint8Array([1]), contentType: "image/png" }], usage: { units: 1, costUsd: 0.04 } });

describe("governedCall", () => {
  it("stops a prompt the DLP policy blocks before any connector sees it", async () => {
    const { store, calls } = memoryStore({ keys: ["firefly"], governance: { firefly: approved("firefly") } });
    const fire = scripted("firefly", image());
    const { hub, seen } = fakeHub((text) => ({ mode: "block", blocked: true, text, findings: [{ kind: "cif", count: 1 }] }));
    const { deps } = depsOf(store, { firefly: fire.adapter }, hub);
    const r = await governedCall(deps, call());
    expect(r.status).toBe("blocked");
    expect(seen).toEqual(["/v1/projects/demo-project/dlp/inspect"]);
    expect(fire.seen).toHaveLength(0);
    expect(calls).toMatchObject([{ status: "blocked", reason: "dlp_block", connector: "firefly", excerpt: null, dlpFindings: [{ kind: "cif", count: 1 }] }]);
  });

  it("sends the masked text the policy gives back, and records the masking", async () => {
    const { store, calls } = memoryStore({ keys: ["firefly"], governance: { firefly: approved("firefly") } });
    const fire = scripted("firefly", image());
    const { hub } = fakeHub((text) => ({ mode: "redact", blocked: false, text: text.replace("12345", "[CIF]"), findings: [{ kind: "cif", count: 1 }] }));
    const { deps, ingested } = depsOf(store, { firefly: fire.adapter }, hub);
    const r = await governedCall(deps, call());
    expect(r).toMatchObject({ status: "ok", mode: "live", assetIds: ["asset-1"], costUsd: 0.04 });
    expect(fire.seen[0]).toMatchObject({ model: "image4_standard", prompt: "a lantern at dusk for customer CIF [CIF]", credentials: { apiKey: "fake-key-firefly" } });
    expect(ingested).toEqual([1]);
    expect(calls[0]).toMatchObject({ status: "ok", dlpMode: "redact", dlpFindings: [{ kind: "cif", count: 1 }], excerpt: "a lantern at dusk for customer CIF [CIF]" });
    expect(JSON.stringify(calls)).not.toContain("fake-key");
  });

  it("refuses when the space has no hub project: nothing goes out uninspected", async () => {
    const { store, calls } = memoryStore();
    const { deps } = depsOf(store, {});
    const r = await governedCall(deps, call({ hubProject: null }));
    expect(r).toMatchObject({ status: "refused", inspection: null });
    expect(calls).toHaveLength(0);
  });

  it("runs in sandbox when the connector has no key, approved or not", async () => {
    const { store, calls } = memoryStore();
    const fire = scripted("firefly");
    const { deps } = depsOf(store, { firefly: fire.adapter });
    const r = await governedCall(deps, call());
    expect(r).toMatchObject({ status: "sandbox", mode: "sandbox", costUsd: 0, target: { connector: "firefly" } });
    expect(r.status === "sandbox" && r.url).toMatch(/^sandbox:\/\/firefly\//);
    expect(fire.seen).toHaveLength(0);
    expect(calls[0]).toMatchObject({ status: "sandbox", mode: "sandbox" });
  });

  it("falls back when the primary's cap is spent, and says so in the thread", async () => {
    const { store, calls } = memoryStore({
      keys: ["firefly", "gptimage"],
      governance: { firefly: approved("firefly", { monthlyCapUsd: 100 }), gptimage: approved("gptimage") },
      spent: { firefly: 100 },
    });
    const fire = scripted("firefly");
    const gpt = scripted("openai-image", image());
    const { deps, events } = depsOf(store, { firefly: fire.adapter, "openai-image": gpt.adapter });
    const r = await governedCall(deps, call());
    expect(r).toMatchObject({ status: "ok", target: { connector: "gptimage", model: "gpt-image-2" }, fallbackFrom: { reason: "connector_cap" } });
    expect(fire.seen).toHaveLength(0);
    expect(calls).toMatchObject([{ status: "ok", connector: "gptimage", fallbackFrom: "firefly:image4_standard" }]);
    expect(events).toHaveLength(1);
    expect(events[0]!.campaign).toBe("campaign-1");
    expect(events[0]!.events[0]).toMatchObject({
      type: "CUSTOM",
      name: "evo.connector_fallback",
      value: { slot: "visual.key_visual", from: "firefly:image4_standard", to: "gptimage:gpt-image-2", reason: "connector_cap" },
    });
  });

  it("refuses both targets once the agent's task cap is spent", async () => {
    const route: Route = { ...fixtureRoute("visual.key_visual"), monthlyCapUsd: 5 };
    const { store } = memoryStore({
      keys: ["firefly", "gptimage"],
      governance: { firefly: approved("firefly"), gptimage: approved("gptimage") },
      routes: [route],
      slotSpent: { "visual.key_visual": 5 },
    });
    const { deps } = depsOf(store, {});
    const r = await governedCall(deps, call());
    // Both targets count the same task's cap: neither may run.
    expect(r).toMatchObject({ status: "refused" });
    expect(r.status === "refused" && r.skipped.map((s) => s.reason)).toEqual(["agent_cap", "agent_cap"]);
  });

  it("falls back on a provider error and records the failed attempt", async () => {
    const { store, calls } = memoryStore({ keys: ["firefly", "gptimage"], governance: { firefly: approved("firefly"), gptimage: approved("gptimage") } });
    const fire = scripted("firefly", { state: "failed", error: "Adobe Firefly answered 503: busy", retryable: true });
    const gpt = scripted("openai-image", image());
    const { deps, events } = depsOf(store, { firefly: fire.adapter, "openai-image": gpt.adapter });
    const r = await governedCall(deps, call());
    expect(r).toMatchObject({ status: "ok", target: { connector: "gptimage" }, fallbackFrom: { reason: "error", message: "Adobe Firefly answered 503: busy" } });
    expect(calls.map((c) => [c.connector, c.status])).toEqual([
      ["firefly", "error"],
      ["gptimage", "ok"],
    ]);
    expect(events[0]!.events[0]).toMatchObject({ name: "evo.connector_fallback", value: { reason: "error" } });
  });

  it("blocks a keyed connector that is not approved and moves to the sandboxed fallback", async () => {
    const { store } = memoryStore({ keys: ["firefly"] });
    const fire = scripted("firefly");
    const { deps } = depsOf(store, { firefly: fire.adapter });
    const r = await governedCall(deps, call());
    expect(r).toMatchObject({ status: "sandbox", target: { connector: "gptimage" }, fallbackFrom: { reason: "not_approved" } });
    expect(fire.seen).toHaveLength(0);
  });

  it("refuses a prompt above the route's data level", async () => {
    const { store, calls } = memoryStore();
    const { deps, events } = depsOf(store, {});
    const r = await governedCall(deps, call({ level: "secret" }));
    expect(r.status).toBe("refused");
    expect(calls).toMatchObject([{ status: "refused", reason: "level", connector: "firefly" }]);
    expect(events[0]!.events[0]).toMatchObject({ name: "evo.connector_fallback", value: { to: null, reason: "level" } });
  });

  it("queues a long job with a webhook URL and reports progress to the thread", async () => {
    const route: Route = { slot: "visual.video_shot", primary: { connector: "kling", model: "kling-v2-1-master" }, fallback: null, maxLevel: "internal", monthlyCapUsd: null };
    const { store, calls, jobs } = memoryStore({ keys: ["kling"], governance: { kling: approved("kling") }, routes: [route] });
    const kling = scripted("kling", { state: "pending", handle: "task-abc", progress: 0 });
    const { deps, events } = depsOf(store, { kling: kling.adapter });
    const r = await governedCall(deps, call({ slot: "visual.video_shot", request: { durationS: 5, aspectRatio: "9:16" } }));
    expect(r).toMatchObject({ status: "pending", jobId: "job-1", callId: "call-1", mode: "live" });
    expect(calls[0]).toMatchObject({ status: "pending", connector: "kling", costUsd: 1.4 });
    expect(jobs).toHaveLength(1);
    expect(jobs[0]).toMatchObject({ webhook: true, handle: "task-abc", job: { connector: "kling", model: "kling-v2-1-master", slot: "visual.video_shot", level: "internal", request: { durationS: 5, aspectRatio: "9:16" } } });
    expect(kling.seen[0]!.webhookUrl).toContain("/api/webhooks/connectors/job-1?token=");
    expect(events[0]!.events[0]).toMatchObject({ name: "evo.connector_progress", value: { job: "job-1", connector: "kling", status: "running", progress: 0 } });
  });

  it("settles a long job whose submit fails, then falls back", async () => {
    const route: Route = { slot: "visual.video_shot", primary: { connector: "veo", model: "veo-3.0-generate-001" }, fallback: { connector: "runway", model: "veo3.1_fast" }, maxLevel: "internal", monthlyCapUsd: null };
    const { store, settled } = memoryStore({ keys: ["veo"], governance: { veo: approved("veo") }, routes: [route] });
    const veo = scripted("veo", { state: "failed", error: "Google Veo answered 429: quota", retryable: true });
    const { deps } = depsOf(store, { veo: veo.adapter });
    const r = await governedCall(deps, call({ slot: "visual.video_shot" }));
    expect(settled).toEqual([{ callId: "call-1", jobId: "job-1", status: "error" }]);
    expect(r).toMatchObject({ status: "sandbox", target: { connector: "runway" }, fallbackFrom: { reason: "error" } });
  });

  it("settles the pending call and the queued job of a long job its provider finishes at once", async () => {
    const route: Route = { slot: "visual.video_shot", primary: { connector: "veo", model: "veo-3.0-generate-001" }, fallback: null, maxLevel: "internal", monthlyCapUsd: null };
    const { store, calls, settled } = memoryStore({ keys: ["veo"], governance: { veo: approved("veo") }, routes: [route] });
    const veo = scripted("veo", { state: "done", outputs: [{ kind: "bytes", bytes: new Uint8Array([1]), contentType: "video/mp4" }], usage: { units: 8, costUsd: 3.2 } });
    const { deps } = depsOf(store, { veo: veo.adapter });
    const r = await governedCall(deps, call({ slot: "visual.video_shot" }));
    expect(r).toMatchObject({ status: "ok", callId: "call-1", jobId: "job-1", assetIds: ["asset-1"] });
    // One call row, the pending one, ended: no second row next to an orphan.
    expect(calls.map((c) => c.status)).toEqual(["pending"]);
    expect(settled).toEqual([{ callId: "call-1", jobId: "job-1", status: "ok" }]);
  });

  it("raises the level when the DLP policy let customer data out unmasked", async () => {
    const { store, calls } = memoryStore();
    const { deps } = depsOf(store, {}, fakeHub((text) => ({ mode: "off", blocked: false, text, findings: [{ kind: "cif", count: 1 }] })).hub);
    const r = await governedCall(deps, call({ level: "public" }));
    expect(r.status).toBe("refused");
    expect(calls).toMatchObject([{ status: "refused", reason: "level" }]);
    // Masked by the policy: the findings did not leave, the level stays.
    const masked = memoryStore();
    const m = depsOf(masked.store, {}, fakeHub((text) => ({ mode: "redact", blocked: false, text, findings: [{ kind: "cif", count: 1 }] })).hub);
    expect((await governedCall(m.deps, call({ level: "internal" }))).status).toBe("sandbox");
  });

  it("skips the target that already failed when a long job falls back", async () => {
    const route: Route = { slot: "visual.video_shot", primary: { connector: "veo", model: "veo-3.0-generate-001" }, fallback: { connector: "runway", model: "veo3.1_fast" }, maxLevel: "internal", monthlyCapUsd: null };
    const { store } = memoryStore({ routes: [route] });
    const { hub, seen } = fakeHub(clean);
    const { deps } = depsOf(store, {}, hub);
    const r = await governedCall(deps, {
      ...call({ slot: "visual.video_shot" }),
      inspected: clean("already inspected"),
      failed: { target: route.primary!, reason: "error", message: "the job failed" },
    });
    expect(seen).toHaveLength(0);
    expect(r).toMatchObject({ status: "sandbox", target: { connector: "runway" }, fallbackFrom: { reason: "error", message: "the job failed" } });
  });

  it("runs an admin's test call on its own target with no route", async () => {
    const { store, calls } = memoryStore();
    const { deps, events } = depsOf(store, {});
    const r = await governedCall(deps, call({ slot: undefined, campaignId: null, target: { connector: "elevenlabs", model: "eleven_v4" } }));
    expect(r).toMatchObject({ status: "sandbox", target: { connector: "elevenlabs" } });
    expect(r.status === "sandbox" && r.url).toMatch(/\.mp3$/);
    expect(calls[0]).toMatchObject({ slot: null, campaignId: null });
    expect(events).toHaveLength(0);
  });

  it("refuses a language model: those go through the hub", async () => {
    const { store } = memoryStore();
    const { deps } = depsOf(store, {});
    const r = await governedCall(deps, call({ slot: undefined, target: { connector: "openai", model: "oa/gpt-5" } }));
    expect(r).toMatchObject({ status: "refused" });
    expect(r.status === "refused" && r.skipped[0]?.reason).toBe("no_route");
  });
});

describe("languageVerdict", () => {
  const hub = {
    gateway: "ok" as const,
    languages: [
      { connector: "openai", models: ["oa/gpt-5"], accounts: 1, inCatalog: true },
      { connector: "deepseek", models: ["ds/deepseek-chat"], accounts: 1, inCatalog: true },
    ],
  };
  const routes = routesWith([
    { slot: "lead.plan", primary: { connector: "deepseek", model: "ds/deepseek-chat" }, fallback: { connector: "openai", model: "oa/gpt-5" }, maxLevel: "internal", monthlyCapUsd: 20 },
    { slot: "copywriter.copy", primary: { connector: "claude", model: "cc/claude-sonnet-4-5" }, fallback: null, maxLevel: "internal", monthlyCapUsd: null },
  ]);

  it("gates hub models by approval, runnability and the role's spend", async () => {
    const { store } = memoryStore({ governance: { openai: approved("openai"), deepseek: approved("deepseek", { regionApproval: null }) } });
    const v = await languageVerdict(store, hub, routes, "space-1", async (role) => (role === "lead" ? 5 : 0));
    const lead = routes.find((r) => r.slot === "lead.plan")!;
    expect(v(lead.primary!, lead)).toMatchObject({ ok: false, reason: "not_approved" });
    expect(v(lead.fallback!, lead)).toEqual({ ok: true, mode: "live" });
    const copy = routes.find((r) => r.slot === "copywriter.copy")!;
    expect(v(copy.primary!, copy)).toMatchObject({ ok: false, reason: "no_route" });
    const picked = crewModels(routes, v);
    expect(picked.lead.models).toEqual(["oa/gpt-5"]);
    expect(picked.copywriter.models).toEqual([]);
  });

  it("puts a role past its cap behind the rest", async () => {
    const { store } = memoryStore({ governance: { openai: approved("openai"), deepseek: approved("deepseek") } });
    const v = await languageVerdict(store, hub, routes, "space-1", async () => 20);
    const lead = routes.find((r) => r.slot === "lead.plan")!;
    expect(v(lead.primary!, lead)).toMatchObject({ ok: false, reason: "agent_cap" });
    expect(crewModels(routes, v).lead.models).toEqual(["ds/deepseek-chat", "oa/gpt-5"]);
  });
});
