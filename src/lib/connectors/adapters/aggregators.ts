import { callJson, httpsUrl, nearestRatio, onHost, priceOf, step, usage } from "./http";
import type { Adapter, AdapterContext, GenerateRequest, Output, Step } from "./types";

// The aggregators: fal.ai's queue API and Replicate's predictions API. One key reaches many models; each model takes
// its own input, so the adapter builds the input from what the model outputs.

const modelOutput = (connector: string, model: string) =>
  ({
    "fal-ai/flux/dev": "image",
    "fal-ai/kling-video/v2.1/standard/text-to-video": "video",
    "black-forest-labs/flux-schnell": "image",
    "minimax/video-01": "video",
  })[model] ?? (connector === "fal" && model.includes("video") ? "video" : "image");

// fal.ai queue: POST https://queue.fal.run/{model} answers a request id with its status and response URLs on
// queue.fal.run; the status reads IN_QUEUE, IN_PROGRESS or COMPLETED, and the response URL holds the model's output.
// `fal_webhook` makes fal post {request_id, status: OK | ERROR, payload, error} when the request ends.
interface FalOutput {
  images?: { url?: string; content_type?: string }[];
  video?: { url?: string; content_type?: string };
}

function falOutputs(payload: FalOutput | null | undefined): Output[] {
  const out: Output[] = [];
  for (const i of payload?.images ?? []) {
    const url = httpsUrl(i.url);
    if (url) out.push({ kind: "url", url, contentType: i.content_type ?? "image/jpeg" });
  }
  const v = httpsUrl(payload?.video?.url);
  if (v) out.push({ kind: "url", url: v, contentType: payload?.video?.content_type ?? "video/mp4" });
  return out;
}

const falDone = (payload: FalOutput | null | undefined, req: GenerateRequest): Step => {
  const outputs = falOutputs(payload);
  if (!outputs.length) return { state: "failed", error: "fal.ai returned no media", retryable: false };
  return { state: "done", outputs, usage: usage(1, priceOf("fal", req.model)) };
};

const falHeaders = (ctx: AdapterContext) => ({ "Content-Type": "application/json", Authorization: `Key ${ctx.credentials.apiKey ?? ""}` });

export const fal: Adapter = {
  id: "fal",
  async submit(req, ctx) {
    return step(async () => {
      if (!/^[a-z0-9-]+\/[a-z0-9./-]+$/.test(req.model) || req.model.includes("..")) throw new Error("bad model name");
      const video = modelOutput("fal", req.model) === "video";
      const input = video
        ? { prompt: req.prompt, duration: req.durationS && req.durationS > 5 ? "10" : "5", aspect_ratio: nearestRatio(req.aspectRatio, ["16:9", "9:16", "1:1"], "16:9") }
        : {
            prompt: req.prompt,
            num_images: 1,
            image_size: { "16:9": "landscape_16_9", "9:16": "portrait_16_9", "4:3": "landscape_4_3", "3:4": "portrait_4_3", "1:1": "square_hd" }[
              nearestRatio(req.aspectRatio, ["16:9", "9:16", "4:3", "3:4", "1:1"], "1:1")
            ],
          };
      const hook = req.webhookUrl ? `?fal_webhook=${encodeURIComponent(req.webhookUrl)}` : "";
      const out = await callJson<{ request_id?: string; response_url?: string; status_url?: string }>(ctx, "fal.ai", `https://queue.fal.run/${req.model}${hook}`, {
        method: "POST",
        headers: falHeaders(ctx),
        body: JSON.stringify(input),
      });
      const handle = onHost(out.response_url, "fal.run");
      if (!out.request_id || !handle) return { state: "failed", error: "fal.ai gave no request", retryable: false };
      return { state: "pending", handle, progress: 0 };
    });
  },
  async poll(handle, req, ctx) {
    return step(async () => {
      const url = onHost(handle, "fal.run");
      if (!url) return { state: "failed", error: "fal.ai gave a response URL off fal.run", retryable: false };
      const status = await callJson<{ status?: string; queue_position?: number }>(ctx, "fal.ai", `${url}/status`, { headers: falHeaders(ctx) });
      if (status.status !== "COMPLETED") return { state: "pending", handle, progress: null };
      const payload = await callJson<FalOutput>(ctx, "fal.ai", url, { headers: falHeaders(ctx) });
      return falDone(payload, req);
    });
  },
  webhook(body, req) {
    const b = body as { request_id?: string; status?: string; payload?: FalOutput; error?: string } | null;
    if (!b || typeof b !== "object" || typeof b.request_id !== "string") return null;
    if (b.status === "OK") return { handle: b.request_id, step: falDone(b.payload, req) };
    return { handle: b.request_id, step: { state: "failed", error: `fal.ai: ${(b.error ?? "the request failed").slice(0, 160)}`, retryable: false } };
  },
};

// Replicate: POST /v1/models/{owner}/{name}/predictions for an official model answers a prediction; GET
// /v1/predictions/{id} reads it again. `webhook` with the `completed` filter makes Replicate post the prediction once.
const REPLICATE = "https://api.replicate.com/v1";

interface Prediction {
  id?: string;
  status?: string;
  output?: unknown;
  error?: string | null;
}

function replicateStep(p: Prediction, req: GenerateRequest): Step {
  const handle = p.id ?? "";
  switch (p.status) {
    case "succeeded": {
      const raw = Array.isArray(p.output) ? p.output : [p.output];
      const kind = modelOutput("replicate", req.model);
      const urls = raw.map(httpsUrl).filter((u): u is string => !!u);
      if (!urls.length) return { state: "failed", error: "Replicate returned no media", retryable: false };
      return {
        state: "done",
        outputs: urls.map((url) => ({ kind: "url" as const, url, contentType: kind === "video" ? "video/mp4" : "image/webp" })),
        usage: usage(urls.length, priceOf("replicate", req.model)),
      };
    }
    case "failed":
    case "canceled":
      return { state: "failed", error: `Replicate: ${(p.error ?? p.status).slice(0, 160)}`, retryable: false };
    default:
      // starting, processing.
      return { state: "pending", handle, progress: null };
  }
}

const replicateHeaders = (ctx: AdapterContext) => ({ "Content-Type": "application/json", Authorization: `Bearer ${ctx.credentials.apiKey ?? ""}` });

export const replicate: Adapter = {
  id: "replicate",
  async submit(req, ctx) {
    return step(async () => {
      if (!/^[a-z0-9_.-]+\/[a-z0-9_.-]+$/.test(req.model)) throw new Error("bad model name");
      const video = modelOutput("replicate", req.model) === "video";
      const input = video
        ? { prompt: req.prompt, prompt_optimizer: true }
        : { prompt: req.prompt, aspect_ratio: nearestRatio(req.aspectRatio, ["1:1", "16:9", "21:9", "3:2", "2:3", "4:5", "5:4", "3:4", "4:3", "9:16", "9:21"], "1:1"), num_outputs: 1 };
      const p = await callJson<Prediction>(ctx, "Replicate", `${REPLICATE}/models/${req.model}/predictions`, {
        method: "POST",
        headers: replicateHeaders(ctx),
        body: JSON.stringify({ input, ...(req.webhookUrl ? { webhook: req.webhookUrl, webhook_events_filter: ["completed"] } : {}) }),
      });
      if (!p.id || !/^[a-z0-9]+$/.test(p.id)) return { state: "failed", error: "Replicate gave no prediction", retryable: false };
      const s = replicateStep(p, req);
      return s.state === "pending" ? { ...s, progress: 0 } : s;
    });
  },
  async poll(handle, req, ctx) {
    return step(async () => {
      if (!/^[a-z0-9]+$/.test(handle)) return { state: "failed", error: "not a Replicate prediction", retryable: false };
      const p = await callJson<Prediction>(ctx, "Replicate", `${REPLICATE}/predictions/${handle}`, { headers: replicateHeaders(ctx) });
      return replicateStep({ ...p, id: p.id ?? handle }, req);
    });
  },
  webhook(body, req) {
    const p = body as Prediction | null;
    if (!p || typeof p !== "object" || typeof p.id !== "string") return null;
    return { handle: p.id, step: replicateStep(p, req) };
  },
};
