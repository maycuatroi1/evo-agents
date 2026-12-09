// The registry of outside AI connectors, by capability. Browser-safe data: the adapters, the vault and the store are
// server only.
//
// A language connector goes through the hub's model gateway: its key is a provider account on the hub
// (`evo-agents hub provider-account`), its models and status come from the hub, and the app only picks which model
// each crew agent's profile uses. Every other connector is an adapter in this app, one per provider API, with its key
// sealed in the app's database.

export const CAPABILITIES = ["language", "image", "video", "voice", "music", "aggregator"] as const;
export type Capability = (typeof CAPABILITIES)[number];

/** Where a connector's provider processes the data it is sent. */
export const REGIONS = ["US", "EU", "SG", "CN", "VN"] as const;
export type Region = (typeof REGIONS)[number];

/** How a connector is priced, for the cap: per image, per second of video, per 1,000 characters (counted by the real
 * length of the text, never rounded up per call), per call or per second of compute. Language models are priced and capped by the hub. */
export type PriceUnit = "token" | "image" | "second" | "kchar" | "call" | "compute_second";

/** The adapter modules, one per provider API (adapters/index.ts). */
export const ADAPTER_IDS = [
  "firefly",
  "openai-image",
  "imagen",
  "gemini-image",
  "flux",
  "veo",
  "runway",
  "kling",
  "luma",
  "elevenlabs",
  "gemini-tts",
  "lyria",
  "fpt-tts",
  "viettel-tts",
  "fal",
  "replicate",
] as const;
export type AdapterId = (typeof ADAPTER_IDS)[number];

export interface ConnectorModel {
  id: string;
  label: string;
  /** The adapter that speaks this model's API; a connector may span two APIs (Imagen and Gemini image). */
  adapter: AdapterId;
  /** What the produced media is. */
  output: "image" | "video" | "audio";
  /** Estimated USD per unit, the cap's estimate before the call; the call records what it cost. */
  price: number;
  /** BCP 47 languages a voice model reads aloud; a voice route's default never points at a model without "vi". */
  languages?: readonly string[];
}

/** A field of a connector's credential: most take one API key, Adobe takes a client id and secret, Kling an access
 * key and a secret key. Values are sealed together and never leave the server. */
export interface KeyField {
  name: string;
  label: string;
}

interface Base {
  id: string;
  name: string;
  /** Two letters for the card's mark. */
  mark: string;
  capability: Capability;
  /** The region its API processes data in, until an admin records the contract's. */
  region: Region;
  unit: PriceUnit;
  /** The provider is in a jurisdiction whose data transfer needs a separate approval before any call. */
  regionGate: boolean;
  /** The provider's page for its API terms, for the approvers. */
  terms: string;
}

export interface HubConnector extends Base {
  route: "hub";
  /** The ids of the hub model catalog's providers this connector covers (`GET /v1/model-catalog`). */
  hubProviders: string[];
}

export interface AdapterConnector extends Base {
  route: "adapter";
  models: ConnectorModel[];
  keyFields: KeyField[];
  /** Jobs run in the background: submit, then poll or a provider webhook. */
  long: boolean;
  /** The provider can call the app back when a job ends. */
  webhook: boolean;
}

export type Connector = HubConnector | AdapterConnector;

const apiKey: KeyField[] = [{ name: "apiKey", label: "API key" }];

export const CONNECTORS: readonly Connector[] = [
  // Language, through the hub gateway.
  { id: "openai", name: "OpenAI", mark: "OA", capability: "language", route: "hub", hubProviders: ["openai"], region: "US", unit: "token", regionGate: false, terms: "https://openai.com/policies/business-terms" },
  { id: "claude", name: "Anthropic Claude", mark: "AN", capability: "language", route: "hub", hubProviders: ["anthropic"], region: "US", unit: "token", regionGate: false, terms: "https://www.anthropic.com/legal/commercial-terms" },
  { id: "gemini", name: "Google Gemini", mark: "GE", capability: "language", route: "hub", hubProviders: ["gemini"], region: "SG", unit: "token", regionGate: false, terms: "https://ai.google.dev/gemini-api/terms" },
  { id: "deepseek", name: "DeepSeek", mark: "DS", capability: "language", route: "hub", hubProviders: ["deepseek"], region: "CN", unit: "token", regionGate: true, terms: "https://platform.deepseek.com/downloads/DeepSeek%20Open%20Platform%20Terms%20of%20Service.html" },
  { id: "qwen", name: "Qwen", mark: "QW", capability: "language", route: "hub", hubProviders: ["alibaba"], region: "SG", unit: "token", regionGate: true, terms: "https://www.alibabacloud.com/help/en/legal/latest/alibaba-cloud-international-website-product-terms-of-service" },
  { id: "kimi", name: "Kimi", mark: "KI", capability: "language", route: "hub", hubProviders: ["moonshot"], region: "CN", unit: "token", regionGate: true, terms: "https://platform.moonshot.ai/docs/agreement/modeluse" },
  { id: "glm", name: "GLM", mark: "GL", capability: "language", route: "hub", hubProviders: ["glm", "zai"], region: "CN", unit: "token", regionGate: true, terms: "https://docs.z.ai/legal-agreement/terms-of-use" },

  // Image.
  {
    id: "firefly", name: "Adobe Firefly", mark: "FF", capability: "image", route: "adapter", region: "US", unit: "image", regionGate: false, long: false, webhook: false,
    terms: "https://developer.adobe.com/firefly-services/docs/firefly-api/",
    keyFields: [{ name: "clientId", label: "Client ID" }, { name: "clientSecret", label: "Client secret" }],
    models: [{ id: "image4_standard", label: "Firefly Image 4", adapter: "firefly", output: "image", price: 0.04 }],
  },
  {
    id: "gptimage", name: "OpenAI gpt-image", mark: "OI", capability: "image", route: "adapter", region: "US", unit: "image", regionGate: false, long: false, webhook: false,
    terms: "https://openai.com/policies/business-terms", keyFields: apiKey,
    models: [
      { id: "gpt-image-2", label: "gpt-image-2", adapter: "openai-image", output: "image", price: 0.07 },
      { id: "gpt-image-1.5", label: "gpt-image-1.5", adapter: "openai-image", output: "image", price: 0.05 },
    ],
  },
  {
    id: "imagen", name: "Google Imagen", mark: "IM", capability: "image", route: "adapter", region: "SG", unit: "image", regionGate: false, long: false, webhook: false,
    terms: "https://ai.google.dev/gemini-api/terms", keyFields: apiKey,
    models: [
      // Gemini API keys of late 2026 reach the Gemini image models; Imagen 4 is left for keys that still have it.
      { id: "gemini-3.1-flash-image", label: "Gemini 3.1 Flash Image", adapter: "gemini-image", output: "image", price: 0.039 },
      { id: "gemini-2.5-flash-image", label: "Gemini 2.5 Flash Image", adapter: "gemini-image", output: "image", price: 0.039 },
      { id: "imagen-4.0-generate-001", label: "Imagen 4", adapter: "imagen", output: "image", price: 0.04 },
    ],
  },
  {
    id: "flux", name: "FLUX", mark: "FX", capability: "image", route: "adapter", region: "EU", unit: "image", regionGate: false, long: true, webhook: false,
    terms: "https://bfl.ai/legal/terms-of-service", keyFields: apiKey,
    models: [
      { id: "flux-kontext-pro", label: "FLUX.1 Kontext pro", adapter: "flux", output: "image", price: 0.04 },
      { id: "flux-pro-1.1", label: "FLUX1.1 pro", adapter: "flux", output: "image", price: 0.04 },
    ],
  },

  // Video: long jobs.
  {
    id: "veo", name: "Google Veo", mark: "VE", capability: "video", route: "adapter", region: "SG", unit: "second", regionGate: false, long: true, webhook: false,
    terms: "https://ai.google.dev/gemini-api/terms", keyFields: apiKey,
    models: [
      { id: "veo-3.0-generate-001", label: "Veo 3", adapter: "veo", output: "video", price: 0.4 },
      { id: "veo-3.0-fast-generate-001", label: "Veo 3 Fast", adapter: "veo", output: "video", price: 0.15 },
    ],
  },
  {
    id: "runway", name: "Runway", mark: "RW", capability: "video", route: "adapter", region: "US", unit: "second", regionGate: false, long: true, webhook: false,
    terms: "https://runwayml.com/terms-of-use", keyFields: apiKey,
    models: [
      { id: "gen4_turbo", label: "Gen-4 Turbo (image to video)", adapter: "runway", output: "video", price: 0.05 },
      { id: "veo3.1_fast", label: "Veo 3.1 Fast (text to video)", adapter: "runway", output: "video", price: 0.15 },
    ],
  },
  {
    id: "kling", name: "Kling", mark: "KL", capability: "video", route: "adapter", region: "SG", unit: "second", regionGate: false, long: true, webhook: true,
    terms: "https://app.klingai.com/global/dev/document-api/protocols/paidServiceProtocol",
    keyFields: [{ name: "accessKey", label: "Access key" }, { name: "secretKey", label: "Secret key" }],
    models: [{ id: "kling-v2-1-master", label: "Kling 2.1 Master", adapter: "kling", output: "video", price: 0.28 }],
  },
  {
    id: "luma", name: "Luma", mark: "LU", capability: "video", route: "adapter", region: "US", unit: "second", regionGate: false, long: true, webhook: true,
    terms: "https://lumalabs.ai/legal/tos", keyFields: apiKey,
    models: [{ id: "ray-2", label: "Ray 2", adapter: "luma", output: "video", price: 0.16 }],
  },

  // Voice.
  {
    id: "elevenlabs", name: "ElevenLabs", mark: "EL", capability: "voice", route: "adapter", region: "EU", unit: "kchar", regionGate: false, long: false, webhook: false,
    terms: "https://elevenlabs.io/terms-of-use", keyFields: apiKey,
    // eleven_multilingual_v2 has no Vietnamese; eleven_v4 does.
    models: [{ id: "eleven_v4", label: "Eleven v4", adapter: "elevenlabs", output: "audio", price: 0.18, languages: ["vi", "en"] }],
  },
  {
    id: "geminitts", name: "Gemini TTS", mark: "GT", capability: "voice", route: "adapter", region: "SG", unit: "kchar", regionGate: false, long: false, webhook: false,
    terms: "https://ai.google.dev/gemini-api/terms", keyFields: apiKey,
    models: [{ id: "gemini-3.8-flash-tts", label: "Gemini 3.8 Flash TTS", adapter: "gemini-tts", output: "audio", price: 0.02, languages: ["vi", "en"] }],
  },
  {
    id: "fptai", name: "FPT.AI TTS", mark: "FP", capability: "voice", route: "adapter", region: "VN", unit: "kchar", regionGate: false, long: true, webhook: false,
    terms: "https://fpt.ai/terms-of-use", keyFields: apiKey,
    models: [{ id: "tts-v5", label: "Text to speech v5", adapter: "fpt-tts", output: "audio", price: 0.01, languages: ["vi"] }],
  },
  {
    id: "viettel", name: "Viettel AI TTS", mark: "VT", capability: "voice", route: "adapter", region: "VN", unit: "kchar", regionGate: false, long: false, webhook: false,
    terms: "https://viettelai.vn/dieu-khoan-su-dung", keyFields: [{ name: "token", label: "API token" }],
    models: [{ id: "speech_synthesis", label: "Speech synthesis", adapter: "viettel-tts", output: "audio", price: 0.01, languages: ["vi"] }],
  },

  // Music: Lyria, priced per clip.
  {
    id: "lyria", name: "Google Lyria", mark: "LY", capability: "music", route: "adapter", region: "SG", unit: "call", regionGate: false, long: false, webhook: false,
    terms: "https://ai.google.dev/gemini-api/terms", keyFields: apiKey,
    models: [
      { id: "lyria-3.5", label: "Lyria 3.5", adapter: "lyria", output: "audio", price: 0.08 },
      { id: "lyria-3-clip-preview", label: "Lyria 3 Clip (preview)", adapter: "lyria", output: "audio", price: 0.04 },
    ],
  },

  // Aggregators: one key reaches many models, and the aggregator is one more data processor to approve.
  {
    id: "fal", name: "fal.ai", mark: "FA", capability: "aggregator", route: "adapter", region: "US", unit: "call", regionGate: false, long: true, webhook: true,
    terms: "https://fal.ai/terms", keyFields: apiKey,
    models: [
      { id: "fal-ai/flux/dev", label: "FLUX.1 dev", adapter: "fal", output: "image", price: 0.025 },
      { id: "fal-ai/kling-video/v2.1/standard/text-to-video", label: "Kling 2.1 Standard", adapter: "fal", output: "video", price: 0.25 },
    ],
  },
  {
    id: "replicate", name: "Replicate", mark: "RP", capability: "aggregator", route: "adapter", region: "US", unit: "compute_second", regionGate: false, long: true, webhook: true,
    terms: "https://replicate.com/terms", keyFields: apiKey,
    models: [
      { id: "black-forest-labs/flux-schnell", label: "FLUX schnell", adapter: "replicate", output: "image", price: 0.003 },
      { id: "minimax/video-01", label: "MiniMax Video-01", adapter: "replicate", output: "video", price: 0.5 },
    ],
  },
];

export function connectorById(id: string): Connector | undefined {
  return CONNECTORS.find((c) => c.id === id);
}

export function adapterConnector(id: string): AdapterConnector | undefined {
  const c = connectorById(id);
  return c?.route === "adapter" ? c : undefined;
}

/** What one call is expected to cost, in USD, from the model's list price and the connector's unit. */
export function estimateUsd(target: RouteTarget, req: { prompt: string; durationS?: number }): number {
  const c = adapterConnector(target.connector);
  const m = c?.models.find((x) => x.id === target.model);
  if (!c || !m) return 0;
  // A voice is priced by the characters it reads: 40 characters cost 0.04 of a thousand, not a whole one.
  const units = c.unit === "second" ? (req.durationS ?? 8) : c.unit === "kchar" ? Array.from(req.prompt).length / 1000 : 1;
  return Math.round(units * m.price * 10_000) / 10_000;
}

export const ADAPTER_CONNECTORS = CONNECTORS.filter((c): c is AdapterConnector => c.route === "adapter");
export const HUB_CONNECTORS = CONNECTORS.filter((c): c is HubConnector => c.route === "hub");
export const ADAPTER_CONNECTOR_IDS = ADAPTER_CONNECTORS.map((c) => c.id) as [string, ...string[]];

/** The language connector of a hub model `<alias>/<model>`, from the catalog's alias of each provider. */
export function hubConnectorOfAlias(alias: string, aliases: Record<string, string>): HubConnector | undefined {
  const provider = Object.entries(aliases).find(([, a]) => a === alias)?.[0];
  return provider ? HUB_CONNECTORS.find((c) => c.hubProviders.includes(provider)) : undefined;
}

/** The data levels of the hub's labels, lowest first: a route names the highest one its prompts may carry. */
export const DATA_LEVELS = ["public", "internal", "customer", "secret"] as const;
export type DataLevel = (typeof DATA_LEVELS)[number];

export function levelAtMost(level: DataLevel, max: DataLevel): boolean {
  return DATA_LEVELS.indexOf(level) <= DATA_LEVELS.indexOf(max);
}

/** The higher of the levels. */
export const highestLevel = (...levels: DataLevel[]): DataLevel => DATA_LEVELS[Math.max(0, ...levels.map((l) => DATA_LEVELS.indexOf(l)))]!;

/** The level every brand space's prompt carries at least: a caller may say higher, never lower. */
export const SPACE_LEVEL: DataLevel = "internal";

/** What an agent asks a model for: one row of the Routing table. */
export interface RouteSlot {
  id: string;
  /** A crew role (src/lib/crew/roles.ts) or another agent of the workspace (graph, curator). */
  agent: string;
  task: string;
  capability: Exclude<Capability, "aggregator">;
}

/** A model a route points at: a language model as the hub names it (`<alias>/<model>`), or an adapter's model. */
export type RouteTarget = { connector: string; model: string };

export interface Route {
  slot: string;
  primary: RouteTarget | null;
  fallback: RouteTarget | null;
  maxLevel: DataLevel;
  /** USD a month for this agent's task; null for no cap. */
  monthlyCapUsd: number | null;
}

export const ROUTE_SLOTS: readonly RouteSlot[] = [
  { id: "lead.plan", agent: "lead", task: "plan", capability: "language" },
  { id: "copywriter.copy", agent: "copywriter", task: "copy", capability: "language" },
  { id: "brand_guardian.brain", agent: "brand_guardian", task: "brain", capability: "language" },
  { id: "compliance.review", agent: "compliance", task: "review", capability: "language" },
  { id: "visual.brief", agent: "visual", task: "brief", capability: "language" },
  { id: "producer.package", agent: "producer", task: "package", capability: "language" },
  { id: "visual.key_visual", agent: "visual", task: "key_visual", capability: "image" },
  { id: "visual.video_shot", agent: "visual", task: "video_shot", capability: "video" },
  { id: "producer.voice_over", agent: "producer", task: "voice_over", capability: "voice" },
  { id: "producer.music", agent: "producer", task: "music", capability: "music" },
  { id: "graph.answer", agent: "graph", task: "answer", capability: "language" },
  { id: "curator.findings", agent: "curator", task: "findings", capability: "language" },
];

export function slotById(id: string): RouteSlot | undefined {
  return ROUTE_SLOTS.find((s) => s.id === id);
}

/** The Routing table before an admin edits it: the adapter routes the mockup shows, language routes left to pick
 * from the hub's models (they depend on the provider accounts the hub holds). */
export const DEFAULT_ROUTES: Record<string, Omit<Route, "slot">> = {
  "visual.key_visual": { primary: { connector: "imagen", model: "gemini-3.1-flash-image" }, fallback: { connector: "gptimage", model: "gpt-image-2" }, maxLevel: "internal", monthlyCapUsd: 100 },
  "visual.video_shot": { primary: { connector: "veo", model: "veo-3.0-fast-generate-001" }, fallback: { connector: "kling", model: "kling-v2-1-master" }, maxLevel: "internal", monthlyCapUsd: 300 },
  "producer.voice_over": { primary: { connector: "geminitts", model: "gemini-3.8-flash-tts" }, fallback: { connector: "elevenlabs", model: "eleven_v4" }, maxLevel: "public", monthlyCapUsd: 20 },
  "producer.music": { primary: { connector: "lyria", model: "lyria-3.5" }, fallback: { connector: "lyria", model: "lyria-3-clip-preview" }, maxLevel: "public", monthlyCapUsd: 100 },
};

export function defaultRoute(slot: string): Route {
  return { slot, primary: null, fallback: null, maxLevel: "internal", monthlyCapUsd: null, ...DEFAULT_ROUTES[slot] };
}

/** Whether a connector's model of `capability` reads Vietnamese: voice models list their languages; other models have
 * nothing to read. */
export function speaksVietnamese(c: Connector, model: string): boolean {
  return c.route === "adapter" && (c.models.find((x) => x.id === model)?.languages ?? []).includes("vi");
}

/** The capability an adapter model serves a slot with: an aggregator's model counts as what it outputs. */
export function servesCapability(c: Connector, model: string, capability: RouteSlot["capability"]): boolean {
  if (c.route === "hub") return capability === "language" && model.length > 0;
  const m = c.models.find((x) => x.id === model);
  if (!m) return false;
  const out = { image: "image", video: "video", voice: "audio", music: "audio", language: null }[capability];
  // Voice and music both output audio: a music connector does not serve a voice slot, nor the reverse.
  if ((capability === "voice" || capability === "music") && c.capability !== capability && c.capability !== "aggregator") return false;
  return m.output === out;
}
