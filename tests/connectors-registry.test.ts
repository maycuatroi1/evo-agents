import { randomBytes } from "node:crypto";
import { describe, expect, it } from "vitest";
import { blankGovernance, gate, missingApprovals, statusOf, type GateInput, type Governance } from "@/lib/connectors/governance";
import { groupLanguages, languageOf, type CatalogProvider, type RunnableModel } from "@/lib/connectors/hub-models";
import {
  ADAPTER_CONNECTORS,
  CAPABILITIES,
  CONNECTORS,
  connectorById,
  defaultRoute,
  HUB_CONNECTORS,
  ROUTE_SLOTS,
  servesCapability,
  speaksVietnamese,
  type Connector,
} from "@/lib/connectors/registry";
import { estimateUsd } from "@/lib/connectors/service";
import { sandboxResult } from "@/lib/connectors/sandbox";
import { vaultFrom } from "@/lib/connectors/vault";

// The registry, the governance gate and the key vault. The vault's master keys are random 32 bytes made here; the
// connector keys are obviously fake strings.

const NOW = new Date("2026-11-15T10:00:00Z");
const approval = { by: "it.reviewer", at: "2026-10-01T00:00:00Z" };

function approved(c: Connector, extra: Partial<Governance> = {}): Governance {
  return { ...blankGovernance(c.id), itApproval: approval, legalApproval: { by: "legal.reviewer", at: approval.at }, regionApproval: c.regionGate ? approval : null, reviewBy: "2027-06-30", ...extra };
}

function input(c: Connector, extra: Partial<GateInput> = {}): GateInput {
  return {
    connector: c,
    governance: approved(c),
    hasKey: true,
    spaceEnabled: true,
    level: "internal",
    maxLevel: "internal",
    connectorSpentUsd: 0,
    agentSpentUsd: 0,
    agentCapUsd: null,
    estimateUsd: 0.04,
    now: NOW,
    ...extra,
  };
}

const firefly = connectorById("firefly")!;
const deepseek = connectorById("deepseek")!;

describe("the registry", () => {
  it("covers every capability, with the connectors of the brief", () => {
    const by = (cap: string) => CONNECTORS.filter((c) => c.capability === cap).map((c) => c.id);
    expect(CAPABILITIES).toEqual(["language", "image", "video", "voice", "music", "aggregator"]);
    expect(by("language")).toEqual(["openai", "claude", "gemini", "deepseek", "qwen", "kimi", "glm"]);
    expect(by("image")).toEqual(["firefly", "gptimage", "imagen", "flux"]);
    expect(by("video")).toEqual(["veo", "runway", "kling", "luma"]);
    expect(by("voice")).toEqual(["elevenlabs", "geminitts", "fptai", "viettel"]);
    expect(by("music")).toEqual(["lyria"]);
    expect(by("aggregator")).toEqual(["fal", "replicate"]);
  });

  it("has unique ids and no Midjourney", () => {
    const ids = CONNECTORS.map((c) => c.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(JSON.stringify(CONNECTORS).toLowerCase()).not.toContain("midjourney");
  });

  it("routes every language model through the hub and every other connector through an adapter", () => {
    expect(HUB_CONNECTORS.every((c) => c.capability === "language" && c.hubProviders.length > 0)).toBe(true);
    expect(ADAPTER_CONNECTORS.every((c) => c.capability !== "language" && c.models.length > 0 && c.keyFields.length > 0)).toBe(true);
    expect(HUB_CONNECTORS.length + ADAPTER_CONNECTORS.length).toBe(CONNECTORS.length);
  });

  it("gates the region of DeepSeek, Qwen, Kimi and GLM only", () => {
    expect(CONNECTORS.filter((c) => c.regionGate).map((c) => c.id)).toEqual(["deepseek", "qwen", "kimi", "glm"]);
  });

  it("marks long and webhook connectors as their APIs work", () => {
    const long = ADAPTER_CONNECTORS.filter((c) => c.long).map((c) => c.id);
    expect(long).toEqual(["flux", "veo", "runway", "kling", "luma", "fptai", "fal", "replicate"]);
    expect(ADAPTER_CONNECTORS.filter((c) => c.webhook).map((c) => c.id)).toEqual(["kling", "luma", "fal", "replicate"]);
    for (const c of ADAPTER_CONNECTORS) if (c.webhook) expect(c.long).toBe(true);
  });

  it("lets an aggregator's model serve the slot of what it outputs", () => {
    const fal = connectorById("fal")!;
    expect(servesCapability(fal, "fal-ai/flux/dev", "image")).toBe(true);
    expect(servesCapability(fal, "fal-ai/flux/dev", "video")).toBe(false);
    expect(servesCapability(fal, "fal-ai/kling-video/v2.1/standard/text-to-video", "video")).toBe(true);
    expect(servesCapability(connectorById("elevenlabs")!, "eleven_v4", "voice")).toBe(true);
    expect(servesCapability(connectorById("lyria")!, "lyria-3.5", "music")).toBe(true);
    expect(servesCapability(connectorById("lyria")!, "lyria-3.5", "voice")).toBe(false);
    expect(servesCapability(connectorById("openai")!, "oa/gpt-5", "language")).toBe(true);
    expect(servesCapability(connectorById("openai")!, "oa/gpt-5", "image")).toBe(false);
    expect(servesCapability(firefly, "no-such-model", "image")).toBe(false);
  });

  it("routes the voice-over to Gemini TTS first and ElevenLabs v4 second, and no default voice model lacks Vietnamese", () => {
    const r = defaultRoute("producer.voice_over");
    expect(r.primary).toEqual({ connector: "geminitts", model: "gemini-3.8-flash-tts" });
    expect(r.fallback).toEqual({ connector: "elevenlabs", model: "eleven_v4" });
    for (const t of [r.primary!, r.fallback!]) expect(speaksVietnamese(connectorById(t.connector)!, t.model)).toBe(true);
    expect(speaksVietnamese(connectorById("elevenlabs")!, "eleven_multilingual_v2")).toBe(false);
    for (const c of ADAPTER_CONNECTORS) if (c.capability === "voice") expect(c.models.some((m) => m.id === "eleven_multilingual_v2")).toBe(false);
  });

  it("routes music to the Lyria models", () => {
    const r = defaultRoute("producer.music");
    expect([r.primary?.model, r.fallback?.model]).toEqual(["lyria-3.5", "lyria-3-clip-preview"]);
  });

  it("estimates a voice call by its real characters", () => {
    const target = { connector: "elevenlabs", model: "eleven_v4" };
    expect(estimateUsd(target, { prompt: "x".repeat(500) })).toBe(0.09);
    expect(estimateUsd(target, { prompt: "x".repeat(2500) })).toBe(0.45);
  });

  it("defaults the media routes to models that serve them", () => {
    for (const s of ROUTE_SLOTS) {
      const r = defaultRoute(s.id);
      for (const t of [r.primary, r.fallback]) if (t) expect(servesCapability(connectorById(t.connector)!, t.model, s.capability)).toBe(true);
    }
    expect(defaultRoute("lead.plan")).toEqual({ slot: "lead.plan", primary: null, fallback: null, maxLevel: "internal", monthlyCapUsd: null });
  });
});

describe("approvals and status", () => {
  it("needs IT and Legal, the region for a gated provider, and a review date not passed", () => {
    expect(missingApprovals(firefly, blankGovernance("firefly"), NOW)).toEqual(["it", "legal"]);
    expect(missingApprovals(deepseek, blankGovernance("deepseek"), NOW)).toEqual(["it", "legal", "region"]);
    expect(missingApprovals(firefly, approved(firefly), NOW)).toEqual([]);
    expect(missingApprovals(deepseek, approved(deepseek, { regionApproval: null }), NOW)).toEqual(["region"]);
    expect(missingApprovals(firefly, approved(firefly, { reviewBy: "2026-11-14" }), NOW)).toEqual(["review"]);
    expect(missingApprovals(firefly, approved(firefly, { reviewBy: "2026-11-15" }), NOW)).toEqual([]);
  });

  it("reads off, approval, key and live", () => {
    expect(statusOf(firefly, approved(firefly, { disabled: true }), true, NOW)).toBe("off");
    expect(statusOf(firefly, blankGovernance("firefly"), true, NOW)).toBe("approval");
    expect(statusOf(firefly, approved(firefly), false, NOW)).toBe("key");
    expect(statusOf(firefly, approved(firefly), true, NOW)).toBe("live");
  });
});

describe("the gate", () => {
  it("lets an approved connector with a key go live", () => {
    expect(gate(input(firefly))).toEqual({ ok: true, mode: "live" });
  });

  it("runs a connector without a key in sandbox, approved or not", () => {
    expect(gate(input(firefly, { hasKey: false, governance: blankGovernance("firefly") }))).toEqual({ ok: true, mode: "sandbox" });
  });

  it("blocks a keyed connector that is not approved, naming what is missing", () => {
    const g = gate(input(deepseek, { governance: approved(deepseek, { regionApproval: null }) }));
    expect(g).toMatchObject({ ok: false, reason: "not_approved" });
    expect(!g.ok && g.message).toContain("region");
  });

  it("checks the switch, the space and the data level before the key", () => {
    expect(gate(input(firefly, { hasKey: false, governance: approved(firefly, { disabled: true }) }))).toMatchObject({ ok: false, reason: "disabled" });
    expect(gate(input(firefly, { hasKey: false, spaceEnabled: false }))).toMatchObject({ ok: false, reason: "space_off" });
    expect(gate(input(firefly, { hasKey: false, level: "customer", maxLevel: "internal" }))).toMatchObject({ ok: false, reason: "level" });
    expect(gate(input(firefly, { level: "public", maxLevel: "internal" }))).toEqual({ ok: true, mode: "live" });
  });

  it("stops at the connector's cap, then the agent's", () => {
    expect(gate(input(firefly, { governance: approved(firefly, { monthlyCapUsd: 100 }), connectorSpentUsd: 99.99 }))).toMatchObject({ ok: false, reason: "connector_cap" });
    expect(gate(input(firefly, { governance: approved(firefly, { monthlyCapUsd: 100 }), connectorSpentUsd: 99.96 }))).toEqual({ ok: true, mode: "live" });
    expect(gate(input(firefly, { agentCapUsd: 10, agentSpentUsd: 9.99 }))).toMatchObject({ ok: false, reason: "agent_cap" });
    expect(gate(input(firefly, { agentCapUsd: 0 }))).toMatchObject({ ok: false, reason: "agent_cap" });
  });

  it("checks in order: disabled, space, level, approval, connector cap, agent cap", () => {
    const all: Partial<GateInput> = {
      governance: { ...blankGovernance("firefly"), disabled: true, monthlyCapUsd: 0 },
      spaceEnabled: false,
      level: "secret",
      agentCapUsd: 0,
    };
    expect(gate(input(firefly, all))).toMatchObject({ reason: "disabled" });
    expect(gate(input(firefly, { ...all, governance: { ...blankGovernance("firefly"), monthlyCapUsd: 0 } }))).toMatchObject({ reason: "space_off" });
    expect(gate(input(firefly, { ...all, governance: { ...blankGovernance("firefly"), monthlyCapUsd: 0 }, spaceEnabled: true }))).toMatchObject({ reason: "level" });
    expect(gate(input(firefly, { ...all, governance: { ...blankGovernance("firefly"), monthlyCapUsd: 0 }, spaceEnabled: true, level: "internal" }))).toMatchObject({ reason: "not_approved" });
    expect(gate(input(firefly, { ...all, governance: approved(firefly, { monthlyCapUsd: 0 }), spaceEnabled: true, level: "internal" }))).toMatchObject({ reason: "connector_cap" });
    expect(gate(input(firefly, { ...all, governance: approved(firefly), spaceEnabled: true, level: "internal" }))).toMatchObject({ reason: "agent_cap" });
  });
});

describe("the vault", () => {
  const master = () => randomBytes(32).toString("base64");

  it("seals and opens a connector's key, and the box never holds it in clear", () => {
    const v = vaultFrom({ CONNECTOR_MASTER_KEY: master() });
    expect(v.ready).toBe(true);
    const sealed = v.seal("luma", { apiKey: "fake-key-123" });
    expect(sealed.box).not.toContain("fake-key-123");
    expect(Buffer.from(sealed.box, "base64url").toString("latin1")).not.toContain("fake-key-123");
    expect(sealed.masterId).toMatch(/^[0-9a-f]{16}$/);
    expect(v.open("luma", sealed)).toEqual({ apiKey: "fake-key-123" });
    expect(v.stale(sealed)).toBe(false);
  });

  it("takes a hex master key too", () => {
    const v = vaultFrom({ CONNECTOR_MASTER_KEY: randomBytes(32).toString("hex") });
    expect(v.open("kling", v.seal("kling", { accessKey: "fake-a", secretKey: "fake-s" }))).toEqual({ accessKey: "fake-a", secretKey: "fake-s" });
  });

  it("does not open a box copied onto another connector, or altered", () => {
    const v = vaultFrom({ CONNECTOR_MASTER_KEY: master() });
    const sealed = v.seal("luma", { apiKey: "fake-key-123" });
    expect(() => v.open("runway", sealed)).toThrow(/another connector or altered/);
    const raw = Buffer.from(sealed.box, "base64url");
    raw[raw.length - 1] = raw[raw.length - 1]! ^ 1;
    expect(() => v.open("luma", { ...sealed, box: raw.toString("base64url") })).toThrow(/another connector or altered/);
  });

  it("opens an old box with the previous master key and says it is stale", () => {
    const oldKey = master();
    const old = vaultFrom({ CONNECTOR_MASTER_KEY: oldKey });
    const sealed = old.seal("veo", { apiKey: "fake-key-123" });
    const rotated = vaultFrom({ CONNECTOR_MASTER_KEY: master(), CONNECTOR_MASTER_KEY_PREVIOUS: oldKey });
    expect(rotated.open("veo", sealed)).toEqual({ apiKey: "fake-key-123" });
    expect(rotated.stale(sealed)).toBe(true);
    const resealed = rotated.seal("veo", rotated.open("veo", sealed));
    expect(rotated.stale(resealed)).toBe(false);
    expect(() => vaultFrom({ CONNECTOR_MASTER_KEY: master() }).open("veo", sealed)).toThrow(/master key that sealed/);
  });

  it("is not ready without a master key, and refuses a short one", () => {
    const v = vaultFrom({});
    expect(v.ready).toBe(false);
    expect(() => v.seal("veo", { apiKey: "fake-key-123" })).toThrow(/not set/);
    expect(() => vaultFrom({ CONNECTOR_MASTER_KEY: randomBytes(16).toString("base64") })).toThrow(/32 bytes/);
  });

  it("names no value in its errors", () => {
    const key = master();
    try {
      vaultFrom({ CONNECTOR_MASTER_KEY: key }).open("veo", { box: "AAAA", masterId: "0000000000000000" });
    } catch (e) {
      expect((e as Error).message).not.toContain(key);
    }
  });
});

describe("the hub's language models", () => {
  const catalog: CatalogProvider[] = [
    { id: "openai", alias: "oa", name: "OpenAI" },
    { id: "anthropic", alias: "cc", name: "Anthropic" },
    { id: "deepseek", alias: "ds", name: "DeepSeek" },
    { id: "zai", alias: "zai", name: "Z.ai" },
  ];
  const runnable: RunnableModel[] = [
    { model: "oa/gpt-5", prefix: "oa", runtimes: ["hub"], accounts: ["acc-1"] },
    { model: "oa/gpt-5-mini", prefix: "oa", runtimes: ["hub"], accounts: ["acc-1", "acc-2"] },
    { model: "cc/claude-sonnet-4-5", prefix: "cc", runtimes: ["hub"], accounts: ["acc-3"] },
    { model: "zai/glm-4.6", prefix: "zai", runtimes: ["hub"], accounts: ["acc-4"] },
    { model: "xx/unknown", prefix: "xx", runtimes: ["hub"], accounts: ["acc-5"] },
  ];

  it("maps a model prefix to its connector by the catalog's alias", () => {
    expect(languageOf("oa", catalog)?.id).toBe("openai");
    expect(languageOf("cc", catalog)?.id).toBe("claude");
    expect(languageOf("zai", catalog)?.id).toBe("glm");
    expect(languageOf("xx", catalog)).toBeUndefined();
  });

  it("groups runnable models and accounts by language connector", () => {
    const g = Object.fromEntries(groupLanguages(catalog, runnable).map((l) => [l.connector, l]));
    expect(Object.keys(g)).toEqual(HUB_CONNECTORS.map((c) => c.id));
    expect(g.openai).toEqual({ connector: "openai", models: ["oa/gpt-5", "oa/gpt-5-mini"], accounts: 2, inCatalog: true });
    expect(g.claude!.models).toEqual(["cc/claude-sonnet-4-5"]);
    expect(g.glm!.models).toEqual(["zai/glm-4.6"]);
    expect(g.deepseek).toEqual({ connector: "deepseek", models: [], accounts: 0, inCatalog: true });
    expect(g.kimi!.inCatalog).toBe(false);
  });
});

describe("the sandbox", () => {
  it("answers the same prompt the same way, with a URL that says sandbox", () => {
    const a = sandboxResult(firefly, "image4_standard", "a lantern at dusk");
    expect(a).toEqual(sandboxResult(firefly, "image4_standard", "a lantern at dusk"));
    expect(a.url).toMatch(/^sandbox:\/\/firefly\/[0-9a-f]{12}\.png$/);
    expect(sandboxResult(firefly, "image4_standard", "another").url).not.toBe(a.url);
    expect(sandboxResult(connectorById("veo")!, "veo-3.0-generate-001", "x").contentType).toBe("video/mp4");
    expect(sandboxResult(connectorById("openai")!, "oa/gpt-5", "x").url).toBeNull();
  });
});
