import { randomBytes } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { describe, expect, it } from "vitest";
import type { Adapter, Step } from "@/lib/connectors/adapters";
import { blankGovernance, type Governance } from "@/lib/connectors/governance";
import { DEFAULT_ROUTES, type Route } from "@/lib/connectors/registry";
import { governedCall, type CallInput, type CallRecord, type ConnectorStore, type JobInput, type KeySource, type ServiceDeps } from "@/lib/connectors/service";
import type { Inspection } from "@/lib/dlp";
import { HubError } from "@/lib/hub";
import { bindProviderAccounts, putDlpPolicy, type ProviderAccountPreset } from "@/lib/platform/approve";
import type { DlpPolicy, PlatformHub, ProviderAccount } from "@/lib/platform/hub-admin";
import { controlKeyring, fieldsOf, forgetProviderKeys, openProviderKey, PLATFORM_PROVIDERS, providerOfConnector, sealProviderKey } from "@/lib/platform/provider-keys";
import type { ControlDb } from "@/db/control/client";
import { keyId, type MasterKeys } from "@/lib/tenant/keys";

const master: MasterKeys = { current: randomBytes(32), previous: null };
const GOOGLE_KEY = "fake-platform-google-key-0001";
const KLING_ACCESS = "fake-kling-access-0001";
const KLING_SECRET = "fake-kling-secret-0001";
const platformApproval = { by: "platform (ops@example.org)", at: "2026-12-01T00:00:00.000Z" };

describe("the platform's provider keys", () => {
  it("seal under the master key and open only for their own provider", () => {
    const sealed = sealProviderKey(master, "google", { apiKey: GOOGLE_KEY });
    expect(sealed.startsWith(`${keyId(master.current!)}.`)).toBe(true);
    expect(sealed).not.toContain(GOOGLE_KEY);
    expect(openProviderKey(master, "google", sealed)).toEqual({ apiKey: GOOGLE_KEY });
    expect(openProviderKey(master, "openai", sealed)).toBeNull();
    expect(openProviderKey({ current: randomBytes(32), previous: null }, "google", sealed)).toBeNull();
    expect(openProviderKey({ current: randomBytes(32), previous: master.current }, "google", sealed)).toEqual({ apiKey: GOOGLE_KEY });
  });

  it("read Kling's access and secret key as JSON or access:secret", () => {
    expect(fieldsOf("kling", `${KLING_ACCESS}:${KLING_SECRET}`)).toEqual({ accessKey: KLING_ACCESS, secretKey: KLING_SECRET });
    expect(fieldsOf("kling", JSON.stringify({ accessKey: KLING_ACCESS, secretKey: KLING_SECRET }))).toEqual({ accessKey: KLING_ACCESS, secretKey: KLING_SECRET });
    expect(() => fieldsOf("kling", KLING_ACCESS)).toThrow(/accessKey:secretKey/);
    expect(() => fieldsOf("google", "  ")).toThrow(/empty/);
    expect(fieldsOf("elevenlabs", ` ${GOOGLE_KEY}\n`)).toEqual({ apiKey: GOOGLE_KEY });
  });

  it("reach every connector of their provider and come from the hub secrets", () => {
    expect(["imagen", "veo", "geminitts", "lyria"].map(providerOfConnector)).toEqual(["google", "google", "google", "google"]);
    expect([providerOfConnector("gptimage"), providerOfConnector("elevenlabs"), providerOfConnector("kling"), providerOfConnector("firefly")]).toEqual(["openai", "elevenlabs", "kling", null]);
    expect(Object.values(PLATFORM_PROVIDERS).map((p) => p.secret)).toEqual(["gemini-api-key", "openai-api-key", "elevenlabs-api-key", "kling-api-key"]);
  });

  it("are read from the control plane once per ttl, with the platform's approval", async () => {
    forgetProviderKeys();
    let reads = 0;
    const rows = [{ provider: "google", sealedKey: sealProviderKey(master, "google", { apiKey: GOOGLE_KEY }), approvedBy: "ops@example.org", addedAt: new Date("2026-12-01T00:00:00Z"), rotatedAt: null }];
    const control = { select: () => ({ from: async () => (reads++, rows) }) } as unknown as ControlDb;
    let now = 0;
    const keyring = controlKeyring(() => control, () => master, 1000, () => now);
    expect(await keyring("veo")).toEqual({ fields: { apiKey: GOOGLE_KEY }, approval: platformApproval });
    expect(await keyring("kling")).toBeNull();
    expect(await keyring("firefly")).toBeNull();
    expect(reads).toBe(1);
    now = 1000;
    await keyring("imagen");
    expect(reads).toBe(2);
    forgetProviderKeys();
  });
});

function platformStore(opts: { spacesOn?: boolean; ownKeys?: string[]; platform?: Record<string, Record<string, string>>; on?: boolean; capUsd?: number; spentUsd?: number; governance?: Record<string, Governance>; routes?: Route[] }) {
  const calls: CallRecord[] = [];
  const jobs: JobInput[] = [];
  const own = opts.ownKeys ?? [];
  const store: ConnectorStore = {
    governance: async (c) => opts.governance?.[c] ?? blankGovernance(c),
    hasKey: async (c) => own.includes(c),
    credentials: async (c, source?: KeySource) => (source === "platform" ? (opts.on === false ? null : (opts.platform?.[c] ?? null)) : own.includes(c) ? { apiKey: `fake-org-key-${c}` } : null),
    spaceEnabled: async (c, _s, unset = false) => unset || !!opts.spacesOn || own.includes(c),
    platformKey: async (c) => (opts.on === false || own.includes(c) || !opts.platform?.[c] ? null : { approval: platformApproval, capUsd: opts.capUsd ?? 50, spentUsd: opts.spentUsd ?? 0 }),
    route: async (slot) => opts.routes?.find((r) => r.slot === slot) ?? { slot, primary: null, fallback: null, maxLevel: "internal", monthlyCapUsd: null, ...DEFAULT_ROUTES[slot] },
    connectorSpent: async () => 0,
    slotSpent: async () => 0,
    record: async (call) => {
      calls.push(call);
      return `call-${calls.length}`;
    },
    enqueue: async (job) => {
      jobs.push(job);
      return { jobId: `job-${jobs.length}`, webhookUrl: null };
    },
    started: async () => undefined,
    settle: async () => true,
  };
  return { store, calls, jobs };
}

function scripted(id: string, ...steps: Step[]) {
  const seen: { model: string; credentials: Record<string, string> }[] = [];
  const adapter: Adapter = {
    id: id as Adapter["id"],
    async submit(req, ctx) {
      seen.push({ model: req.model, credentials: ctx.credentials });
      const s = steps.shift();
      if (!s) throw new Error("no scripted step");
      return s;
    },
    webhook: () => null,
  };
  return { adapter, seen };
}

const clean = (text: string): Inspection => ({ mode: "redact", blocked: false, text, findings: [] });

function depsOf(store: ConnectorStore, adapters: Record<string, Adapter>): ServiceDeps {
  return {
    store,
    hub: async (_path: string, init: RequestInit) => Response.json(clean((JSON.parse(String(init.body)) as { text: string }).text)),
    http: (async () => {
      throw new Error("no network in tests");
    }) as typeof fetch,
    adapters,
    ingest: async (outputs) => outputs.map((_, i) => `asset-${i + 1}`),
    emit: async () => undefined,
    now: () => new Date("2026-12-09T10:00:00Z"),
  };
}

const call = (extra: Partial<CallInput> = {}): CallInput => ({
  slot: "visual.key_visual",
  spaceId: "space-1",
  hubProject: "cw-acme",
  campaignId: "campaign-1",
  prompt: "a lantern at dusk",
  level: "internal",
  login: "admin",
  memberId: "member-1",
  ...extra,
});

const image = (): Step => ({ state: "done", outputs: [{ kind: "bytes", bytes: new Uint8Array([1]), contentType: "image/png" }], usage: { units: 1, costUsd: 0.039 } });

describe("a connector without a key of its own", () => {
  it("calls live with the platform's key under the platform's approval, and logs the call as the platform's", async () => {
    const { store, calls } = platformStore({ platform: { imagen: { apiKey: GOOGLE_KEY } } });
    const gemini = scripted("gemini-image", image());
    const r = await governedCall(depsOf(store, { "gemini-image": gemini.adapter }), call());
    expect(r).toMatchObject({ status: "ok", mode: "live", target: { connector: "imagen", model: "gemini-3.1-flash-image" } });
    expect(gemini.seen[0]!.credentials).toEqual({ apiKey: GOOGLE_KEY });
    expect(calls).toMatchObject([{ status: "ok", mode: "live", connector: "imagen", source: "platform" }]);
    expect(JSON.stringify({ r, calls })).not.toContain(GOOGLE_KEY);
  });

  it("calls with the organization's own key when it has one", async () => {
    const approval = { by: "it", at: "2026-12-01T00:00:00Z" };
    const { store, calls } = platformStore({ ownKeys: ["imagen"], platform: { imagen: { apiKey: GOOGLE_KEY } }, governance: { imagen: { ...blankGovernance("imagen"), itApproval: approval, legalApproval: approval } } });
    const gemini = scripted("gemini-image", image());
    await governedCall(depsOf(store, { "gemini-image": gemini.adapter }), call());
    expect(gemini.seen[0]!.credentials).toEqual({ apiKey: "fake-org-key-imagen" });
    expect(calls[0]).toMatchObject({ source: "org" });
  });

  it("stops at the organization's monthly cap of platform calls", async () => {
    const { store, calls } = platformStore({ platform: { imagen: { apiKey: GOOGLE_KEY }, gptimage: { apiKey: "fake-platform-openai-key" } }, capUsd: 50, spentUsd: 49.99 });
    const gemini = scripted("gemini-image", image());
    const gpt = scripted("openai-image", image());
    const r = await governedCall(depsOf(store, { "gemini-image": gemini.adapter, "openai-image": gpt.adapter }), call());
    expect(r).toMatchObject({ status: "refused", skipped: [{ reason: "platform_cap" }, { reason: "platform_cap" }] });
    expect(gemini.seen).toEqual([]);
    expect(gpt.seen).toEqual([]);
    expect(calls).toMatchObject([{ status: "refused", reason: "platform_cap", costUsd: 0 }]);
  });

  it("runs in sandbox when the platform admin turned the platform's keys off", async () => {
    const { store, calls } = platformStore({ on: false, spacesOn: true, platform: { imagen: { apiKey: GOOGLE_KEY } } });
    const r = await governedCall(depsOf(store, {}), call());
    expect(r).toMatchObject({ status: "sandbox", mode: "sandbox", target: { connector: "imagen" } });
    expect(calls).toMatchObject([{ status: "sandbox", mode: "sandbox" }]);
    expect(calls[0]!.source).toBeUndefined();
  });

  it("is still refused when the organization's admin switched it off", async () => {
    const { store } = platformStore({ platform: { imagen: { apiKey: GOOGLE_KEY } }, governance: { imagen: { ...blankGovernance("imagen"), disabled: true } } });
    const r = await governedCall(depsOf(store, {}), call({ slot: undefined, target: { connector: "imagen", model: "gemini-3.1-flash-image" } }));
    expect(r).toMatchObject({ status: "refused", skipped: [{ reason: "disabled" }] });
  });

  it("turns Kling on as soon as the platform holds its key", async () => {
    const route: Route = { slot: "visual.video_shot", primary: { connector: "kling", model: "kling-v2-1-master" }, fallback: null, maxLevel: "internal", monthlyCapUsd: null };
    const without = platformStore({ routes: [route], spacesOn: true });
    expect(await governedCall(depsOf(without.store, {}), call({ slot: "visual.video_shot", request: { durationS: 5 } }))).toMatchObject({ status: "sandbox", mode: "sandbox" });
    const { store, calls, jobs } = platformStore({ routes: [route], platform: { kling: { accessKey: KLING_ACCESS, secretKey: KLING_SECRET } } });
    const kling = scripted("kling", { state: "pending", handle: "task-1", progress: 0 });
    const r = await governedCall(depsOf(store, { kling: kling.adapter }), call({ slot: "visual.video_shot", request: { durationS: 5 } }));
    expect(r).toMatchObject({ status: "pending", mode: "live", target: { connector: "kling" } });
    expect(kling.seen[0]!.credentials).toEqual({ accessKey: KLING_ACCESS, secretKey: KLING_SECRET });
    expect(calls[0]).toMatchObject({ status: "pending", source: "platform" });
    expect(jobs[0]).toMatchObject({ source: "platform" });
    expect(JSON.stringify({ calls, jobs })).not.toContain(KLING_SECRET);
  });
});

describe("the default routes of table 4.6", () => {
  it("send the key visual, the video shot and the voice to models the platform's keys reach, under their caps", () => {
    expect(DEFAULT_ROUTES["visual.key_visual"]).toMatchObject({ primary: { connector: "imagen" }, fallback: { connector: "gptimage" }, monthlyCapUsd: 100 });
    expect(DEFAULT_ROUTES["visual.video_shot"]).toMatchObject({ primary: { connector: "veo", model: "veo-3.0-fast-generate-001" }, monthlyCapUsd: 300 });
    expect(DEFAULT_ROUTES["producer.voice_over"]).toMatchObject({ primary: { connector: "geminitts" }, fallback: { connector: "elevenlabs" }, monthlyCapUsd: 20 });
    for (const r of Object.values(DEFAULT_ROUTES)) for (const t of [r.primary, r.fallback]) expect(providerOfConnector(t!.connector)).not.toBeNull();
  });
});

function fakeHub(opts: { accounts?: Record<string, ProviderAccount>; refuseKinds?: number } = {}) {
  const accounts = new Map(Object.entries(opts.accounts ?? {}));
  const policies: DlpPolicy[] = [];
  const calls: string[] = [];
  const hub = {
    async providerAccount(name: string) {
      calls.push(`GET ${name}`);
      return accounts.get(name) ?? null;
    },
    async putProviderAccount(name: string, account: ProviderAccount) {
      calls.push(`PUT ${name}`);
      accounts.set(name, account);
    },
    async setProviderAccountProjects(name: string, projects: string[]) {
      calls.push(`PATCH ${name}`);
      accounts.get(name)!.projects = projects;
    },
    async putDlpPolicy(_project: string, policy: DlpPolicy) {
      if (opts.refuseKinds && policy.kinds.includes("card_number")) throw new HubError(opts.refuseKinds, "unknown kind card_number");
      policies.push(policy);
    },
  } as unknown as PlatformHub;
  return { hub, accounts, policies, calls };
}

describe("approval on the hub", () => {
  const presets = path.resolve("presets", "saas");

  it("binds the project to the OpenAI and Gemini provider accounts, adding it to one that exists", async () => {
    const preset = JSON.parse(await readFile(path.join(presets, "provider-accounts.json"), "utf8")) as ProviderAccountPreset;
    expect(preset.accounts).toMatchObject({ "openai-creative": { provider: "openai", from_secret: "openai-api-key" }, "gemini-creative": { provider: "gemini", from_secret: "gemini-api-key" } });
    const fake = fakeHub({ accounts: { "openai-creative": { provider: "openai", projects: ["creative-demo"] } } });
    expect(await bindProviderAccounts(fake.hub, "cw-acme", preset)).toEqual(["openai-creative", "gemini-creative"]);
    expect(fake.accounts.get("openai-creative")!.projects).toEqual(["creative-demo", "cw-acme"]);
    expect(fake.accounts.get("gemini-creative")).toMatchObject({ provider: "gemini", from_secret: "gemini-api-key", projects: ["cw-acme"] });
    expect(fake.calls).toEqual(["GET openai-creative", "PATCH openai-creative", "GET gemini-creative", "PUT gemini-creative"]);
    expect(await bindProviderAccounts(fake.hub, "cw-acme", preset)).toEqual([]);
  });

  it("turns on the three newer DLP kinds, and keeps the older policy on a hub that refuses them", async () => {
    const policy = JSON.parse(await readFile(path.join(presets, "dlp-policy.json"), "utf8")) as DlpPolicy;
    expect(policy.kinds).toEqual(expect.arrayContaining(["card_number", "contract_number", "customer_phone", "cif"]));
    const knows = fakeHub();
    expect((await putDlpPolicy(knows.hub, "cw-acme", policy)).kinds).toContain("customer_phone");
    const older = fakeHub({ refuseKinds: 422 });
    expect((await putDlpPolicy(older.hub, "cw-acme", policy)).kinds).toEqual(["cif", "national_id", "account_number", "financial_figure", "contract_keyword"]);
    expect(older.policies).toHaveLength(1);
    await expect(putDlpPolicy(fakeHub({ refuseKinds: 500 }).hub, "cw-acme", policy)).rejects.toBeInstanceOf(HubError);
  });
});
