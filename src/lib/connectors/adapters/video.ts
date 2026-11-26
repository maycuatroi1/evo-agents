import { createHmac } from "node:crypto";
import { callJson, httpsUrl, nearestRatio, onHost, priceOf, step, usage } from "./http";
import { ProviderError, type Adapter, type AdapterContext, type GenerateRequest, type Step } from "./types";

// The video adapters: Google Veo through the Gemini API, Runway, Kling and Luma Dream Machine. Every one is a long
// job: submit answers a handle, a poll (or, for Kling and Luma, a webhook) answers the video's URL.

const json = { "Content-Type": "application/json" };
const fraction = (p: unknown) => (typeof p === "number" && p >= 0 && p <= 1 ? p : null);

// Google Veo: `:predictLongRunning` answers an operation; GET on the operation's name answers `done` and the
// generated samples. The sample's URI is on the Gemini API host and is downloaded with the same key.
const GEMINI = "https://generativelanguage.googleapis.com/v1beta";

interface VeoOperation {
  name?: string;
  done?: boolean;
  error?: { message?: string };
  response?: {
    generateVideoResponse?: {
      generatedSamples?: { video?: { uri?: string } }[];
      raiMediaFilteredReasons?: string[];
    };
  };
}

export const veo: Adapter = {
  id: "veo",
  async submit(req, ctx) {
    return step(async () => {
      if (!/^veo-[a-z0-9.-]+$/.test(req.model)) throw new Error("bad model name");
      const out = await callJson<VeoOperation>(ctx, "Google Veo", `${GEMINI}/models/${req.model}:predictLongRunning`, {
        method: "POST",
        headers: { ...json, "x-goog-api-key": ctx.credentials.apiKey ?? "" },
        body: JSON.stringify({
          instances: [{ prompt: req.prompt }],
          parameters: { aspectRatio: nearestRatio(req.aspectRatio, ["16:9", "9:16"], "16:9") },
        }),
      });
      if (!out.name || !/^models\/[a-z0-9.-]+\/operations\/[A-Za-z0-9_-]+$/.test(out.name)) {
        return { state: "failed", error: "Google Veo gave no operation", retryable: false };
      }
      return { state: "pending", handle: out.name, progress: 0 };
    });
  },
  async poll(handle, req, ctx) {
    return step(async () => {
      if (!/^models\/[a-z0-9.-]+\/operations\/[A-Za-z0-9_-]+$/.test(handle)) {
        return { state: "failed", error: "not a Veo operation", retryable: false };
      }
      const key = ctx.credentials.apiKey ?? "";
      const op = await callJson<VeoOperation>(ctx, "Google Veo", `${GEMINI}/${handle}`, { headers: { "x-goog-api-key": key } });
      if (!op.done) return { state: "pending", handle, progress: null };
      if (op.error) return { state: "failed", error: `Google Veo: ${(op.error.message ?? "the job failed").slice(0, 160)}`, retryable: false };
      const res = op.response?.generateVideoResponse;
      const uris = (res?.generatedSamples ?? []).map((s) => onHost(s.video?.uri, "generativelanguage.googleapis.com")).filter((u): u is string => !!u);
      if (!uris.length) {
        const filtered = res?.raiMediaFilteredReasons?.[0];
        return { state: "failed", error: filtered ? `Google Veo filtered the video: ${filtered.slice(0, 120)}` : "Google Veo returned no video", retryable: false };
      }
      // Veo 3 renders 8 seconds a sample.
      return {
        state: "done",
        outputs: uris.map((url) => ({ kind: "url" as const, url, contentType: "video/mp4", headers: { "x-goog-api-key": key } })),
        usage: usage(8 * uris.length, priceOf("veo", req.model)),
      };
    });
  },
};

// Runway API: gen4_turbo turns an image into video (POST v1/image_to_video), the Veo models on Runway take text
// (POST v1/text_to_video). Both answer a task id; GET /v1/tasks/{id} answers its status, progress and output URLs.
const RUNWAY = "https://api.dev.runwayml.com/v1";
const RUNWAY_VERSION = "2024-11-06";
const RUNWAY_RATIOS: Record<string, string[]> = {
  gen4_turbo: ["1280:720", "720:1280", "1104:832", "832:1104", "960:960", "1584:672"],
  "veo3.1_fast": ["1280:720", "720:1280"],
};

function runwayRatio(model: string, ratio: string | undefined): string {
  const allowed = RUNWAY_RATIOS[model] ?? ["1280:720"];
  return nearestRatio(ratio, allowed, allowed[0]!);
}

const runwayHeaders = (ctx: AdapterContext) => ({ ...json, Authorization: `Bearer ${ctx.credentials.apiKey ?? ""}`, "X-Runway-Version": RUNWAY_VERSION });
const runwaySeconds = (req: GenerateRequest) => (req.model === "gen4_turbo" ? (req.durationS && req.durationS > 5 ? 10 : 5) : 8);

export const runway: Adapter = {
  id: "runway",
  async submit(req, ctx) {
    return step(async () => {
      const imageToVideo = req.model === "gen4_turbo";
      if (imageToVideo && !httpsUrl(req.imageUrl)) {
        return { state: "failed", error: "Runway Gen-4 Turbo starts from an image: the call has none", retryable: false };
      }
      const body = imageToVideo
        ? { model: req.model, promptImage: req.imageUrl, promptText: req.prompt.slice(0, 1000), ratio: runwayRatio(req.model, req.aspectRatio), duration: runwaySeconds(req) }
        : { model: req.model, promptText: req.prompt.slice(0, 1000), ratio: runwayRatio(req.model, req.aspectRatio), duration: runwaySeconds(req) };
      const out = await callJson<{ id?: string }>(ctx, "Runway", `${RUNWAY}/${imageToVideo ? "image_to_video" : "text_to_video"}`, {
        method: "POST",
        headers: runwayHeaders(ctx),
        body: JSON.stringify(body),
      });
      if (!out.id || !/^[A-Za-z0-9-]+$/.test(out.id)) return { state: "failed", error: "Runway gave no task", retryable: false };
      return { state: "pending", handle: out.id, progress: 0 };
    });
  },
  async poll(handle, req, ctx) {
    return step(async () => {
      if (!/^[A-Za-z0-9-]+$/.test(handle)) return { state: "failed", error: "not a Runway task", retryable: false };
      const t = await callJson<{ status?: string; progress?: number; output?: string[]; failure?: string; failureCode?: string }>(
        ctx,
        "Runway",
        `${RUNWAY}/tasks/${handle}`,
        { headers: runwayHeaders(ctx) },
      );
      switch (t.status) {
        case "SUCCEEDED": {
          const urls = (t.output ?? []).map(httpsUrl).filter((u): u is string => !!u);
          if (!urls.length) return { state: "failed", error: "Runway returned no video", retryable: false };
          return { state: "done", outputs: urls.map((url) => ({ kind: "url" as const, url, contentType: "video/mp4" })), usage: usage(runwaySeconds(req), priceOf("runway", req.model)) };
        }
        case "FAILED":
        case "CANCELLED":
          return { state: "failed", error: `Runway: ${(t.failure ?? t.status).slice(0, 160)}`, retryable: (t.failureCode ?? "").startsWith("INTERNAL") };
        default:
          // PENDING, RUNNING, THROTTLED.
          return { state: "pending", handle, progress: fraction(t.progress) };
      }
    });
  },
};

// Kling AI: each call is signed with a short JWT (HS256) of the access key and secret key. A text2video task
// answers a task id, GET on it answers task_status and the videos; `callback_url` makes Kling post the same task
// object when it ends. Kling answers HTTP 200 with a non-zero `code` for a refusal.
const KLING = "https://api-singapore.klingai.com/v1/videos/text2video";

const b64url = (v: string | Buffer) => Buffer.from(v).toString("base64url");

export function klingToken(accessKey: string, secretKey: string, nowMs = Date.now()): string {
  const now = Math.floor(nowMs / 1000);
  const head = b64url(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const body = b64url(JSON.stringify({ iss: accessKey, exp: now + 1800, nbf: now - 5 }));
  const sig = createHmac("sha256", secretKey).update(`${head}.${body}`).digest("base64url");
  return `${head}.${body}.${sig}`;
}

interface KlingTask {
  task_id?: string;
  task_status?: string;
  task_status_msg?: string;
  task_result?: { videos?: { url?: string; duration?: string }[] };
}

function klingStep(task: KlingTask, req: GenerateRequest): Step {
  const handle = task.task_id ?? "";
  switch (task.task_status) {
    case "succeed": {
      const videos = (task.task_result?.videos ?? []).filter((v) => httpsUrl(v.url));
      if (!videos.length) return { state: "failed", error: "Kling returned no video", retryable: false };
      const seconds = videos.reduce((s, v) => s + (Number(v.duration) || 5), 0);
      return { state: "done", outputs: videos.map((v) => ({ kind: "url" as const, url: v.url!, contentType: "video/mp4" })), usage: usage(seconds, priceOf("kling", req.model)) };
    }
    case "failed":
      return { state: "failed", error: `Kling: ${(task.task_status_msg ?? "the task failed").slice(0, 160)}`, retryable: false };
    default:
      return { state: "pending", handle, progress: null };
  }
}

async function klingCall(ctx: AdapterContext, url: string, init: RequestInit): Promise<KlingTask> {
  const token = klingToken(ctx.credentials.accessKey ?? "", ctx.credentials.secretKey ?? "", ctx.now?.() ?? Date.now());
  const out = await callJson<{ code?: number; message?: string; data?: KlingTask }>(ctx, "Kling", url, {
    ...init,
    headers: { ...json, Authorization: `Bearer ${token}` },
  });
  if (out.code !== 0 || !out.data) {
    // 1300s are rate limits and 5000s server errors in Kling's codes; the rest are the request's own fault.
    const code = out.code ?? 0;
    const again = (code >= 1300 && code < 1400) || code >= 5000;
    throw new ProviderError(200, `Kling refused (${code}): ${(out.message ?? "").slice(0, 120)}`, again);
  }
  return out.data;
}

export const kling: Adapter = {
  id: "kling",
  async submit(req, ctx) {
    return step(async () => {
      const task = await klingCall(ctx, KLING, {
        method: "POST",
        body: JSON.stringify({
          model_name: req.model,
          prompt: req.prompt.slice(0, 2500),
          duration: req.durationS && req.durationS > 5 ? "10" : "5",
          aspect_ratio: nearestRatio(req.aspectRatio, ["16:9", "9:16", "1:1"], "16:9"),
          ...(req.webhookUrl ? { callback_url: req.webhookUrl } : {}),
        }),
      });
      if (!task.task_id || !/^[A-Za-z0-9_-]+$/.test(task.task_id)) return { state: "failed", error: "Kling gave no task", retryable: false };
      return { state: "pending", handle: task.task_id, progress: 0 };
    });
  },
  async poll(handle, req, ctx) {
    return step(async () => {
      if (!/^[A-Za-z0-9_-]+$/.test(handle)) return { state: "failed", error: "not a Kling task", retryable: false };
      const task = await klingCall(ctx, `${KLING}/${handle}`, { method: "GET" });
      return klingStep({ ...task, task_id: task.task_id ?? handle }, req);
    });
  },
  webhook(body, req) {
    const task = body as KlingTask | null;
    if (!task || typeof task !== "object" || typeof task.task_id !== "string") return null;
    return { handle: task.task_id, step: klingStep(task, req) };
  },
};

// Luma Dream Machine: POST a generation, GET it by id; `callback_url` makes Luma post the generation on each change
// of state. `assets.video` is the finished video's URL.
const LUMA = "https://api.lumalabs.ai/dream-machine/v1/generations";

interface LumaGeneration {
  id?: string;
  state?: string;
  failure_reason?: string | null;
  assets?: { video?: string | null } | null;
}

function lumaStep(g: LumaGeneration, req: GenerateRequest): Step {
  const handle = g.id ?? "";
  switch (g.state) {
    case "completed": {
      const url = httpsUrl(g.assets?.video);
      if (!url) return { state: "failed", error: "Luma returned no video", retryable: false };
      return { state: "done", outputs: [{ kind: "url", url, contentType: "video/mp4" }], usage: usage(lumaSeconds(req), priceOf("luma", req.model)) };
    }
    case "failed":
      return { state: "failed", error: `Luma: ${(g.failure_reason ?? "the generation failed").slice(0, 160)}`, retryable: false };
    default:
      // queued, dreaming.
      return { state: "pending", handle, progress: null };
  }
}

const lumaSeconds = (req: GenerateRequest) => (req.durationS && req.durationS > 5 ? 9 : 5);

export const luma: Adapter = {
  id: "luma",
  async submit(req, ctx) {
    return step(async () => {
      const g = await callJson<LumaGeneration>(ctx, "Luma", LUMA, {
        method: "POST",
        headers: { ...json, accept: "application/json", Authorization: `Bearer ${ctx.credentials.apiKey ?? ""}` },
        body: JSON.stringify({
          prompt: req.prompt,
          model: req.model,
          aspect_ratio: nearestRatio(req.aspectRatio, ["1:1", "16:9", "9:16", "4:3", "3:4", "21:9", "9:21"], "16:9"),
          duration: `${lumaSeconds(req)}s`,
          resolution: "720p",
          ...(req.webhookUrl ? { callback_url: req.webhookUrl } : {}),
        }),
      });
      if (!g.id || !/^[A-Za-z0-9-]+$/.test(g.id)) return { state: "failed", error: "Luma gave no generation", retryable: false };
      const s = lumaStep(g, req);
      return s.state === "pending" ? { ...s, progress: 0 } : s;
    });
  },
  async poll(handle, req, ctx) {
    return step(async () => {
      if (!/^[A-Za-z0-9-]+$/.test(handle)) return { state: "failed", error: "not a Luma generation", retryable: false };
      const g = await callJson<LumaGeneration>(ctx, "Luma", `${LUMA}/${handle}`, {
        headers: { accept: "application/json", Authorization: `Bearer ${ctx.credentials.apiKey ?? ""}` },
      });
      return lumaStep({ ...g, id: g.id ?? handle }, req);
    });
  },
  webhook(body, req) {
    const g = body as LumaGeneration | null;
    if (!g || typeof g !== "object" || typeof g.id !== "string") return null;
    return { handle: g.id, step: lumaStep(g, req) };
  },
};
