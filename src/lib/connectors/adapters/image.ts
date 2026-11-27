import { callJson, fromBase64, httpsUrl, nearestRatio, onHost, priceOf, step, usage } from "./http";
import type { Adapter, AdapterContext, GenerateRequest, Step } from "./types";

// The image adapters: Adobe Firefly Services, OpenAI Images (gpt-image), the Gemini API's Imagen and Gemini image
// models, and Black Forest Labs' FLUX API. Each request and answer follows the provider's public API reference.

const json = { "Content-Type": "application/json" };

// Adobe Firefly Services v3: an OAuth server-to-server token from Adobe IMS, then a synchronous generate call. The
// answer holds presigned URLs of the images.
const FIREFLY_SIZES: Record<string, { width: number; height: number }> = {
  "1:1": { width: 2048, height: 2048 },
  "16:9": { width: 2688, height: 1536 },
  "9:16": { width: 1536, height: 2688 },
  "4:3": { width: 2304, height: 1792 },
  "3:4": { width: 1792, height: 2304 },
};

export const firefly: Adapter = {
  id: "firefly",
  async submit(req, ctx) {
    return step(async () => {
      const { clientId, clientSecret } = ctx.credentials;
      const form = new URLSearchParams({
        grant_type: "client_credentials",
        client_id: clientId ?? "",
        client_secret: clientSecret ?? "",
        scope: "openid,AdobeID,session,additional_info,read_organizations,firefly_api,ff_apis",
      });
      const token = await callJson<{ access_token: string }>(ctx, "Adobe IMS", "https://ims-na1.adobelogin.com/ims/token/v3", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: form.toString(),
      });
      const size = FIREFLY_SIZES[nearestRatio(req.aspectRatio, Object.keys(FIREFLY_SIZES), "1:1")]!;
      const out = await callJson<{ outputs?: { seed: number; image?: { url?: string } }[] }>(ctx, "Adobe Firefly", "https://firefly-api.adobe.io/v3/images/generate", {
        method: "POST",
        headers: { ...json, Authorization: `Bearer ${token.access_token}`, "x-api-key": clientId ?? "", "x-model-version": req.model },
        body: JSON.stringify({ prompt: req.prompt, numVariations: 1, size, contentClass: "photo" }),
      });
      const urls = (out.outputs ?? []).map((o) => httpsUrl(o.image?.url)).filter((u): u is string => !!u);
      if (!urls.length) return { state: "failed", error: "Adobe Firefly returned no image", retryable: false };
      return { state: "done", outputs: urls.map((url) => ({ kind: "url" as const, url, contentType: "image/jpeg" })), usage: usage(urls.length, priceOf("firefly", req.model)) };
    });
  },
};

// OpenAI Images API: gpt-image models answer base64 PNGs and the tokens they used, priced per token.
const OPENAI_SIZES: Record<string, string> = { "1:1": "1024x1024", "3:2": "1536x1024", "2:3": "1024x1536" };

export const openaiImage: Adapter = {
  id: "openai-image",
  async submit(req, ctx) {
    return step(async () => {
      const size = OPENAI_SIZES[nearestRatio(req.aspectRatio, Object.keys(OPENAI_SIZES), "1:1")];
      const out = await callJson<{ data?: { b64_json?: string }[]; usage?: { input_tokens?: number; output_tokens?: number } }>(
        ctx,
        "OpenAI",
        "https://api.openai.com/v1/images/generations",
        {
          method: "POST",
          headers: { ...json, Authorization: `Bearer ${ctx.credentials.apiKey}` },
          body: JSON.stringify({ model: req.model, prompt: req.prompt, n: 1, size }),
        },
      );
      const images = (out.data ?? []).map((d) => d.b64_json).filter((b): b is string => !!b);
      if (!images.length) return { state: "failed", error: "OpenAI returned no image", retryable: false };
      // gpt-image models: about 5 USD per million text input tokens, 40 USD per million image output tokens.
      const tokensIn = out.usage?.input_tokens ?? 0;
      const tokensOut = out.usage?.output_tokens ?? 0;
      const cost = tokensIn || tokensOut ? (tokensIn * 5 + tokensOut * 40) / 1_000_000 : priceOf("gptimage", req.model);
      return {
        state: "done",
        outputs: images.map((b) => ({ kind: "bytes" as const, bytes: fromBase64(b), contentType: "image/png" })),
        usage: { units: images.length, costUsd: Math.round(cost * 10_000) / 10_000 },
      };
    });
  },
};

// The Gemini API (generativelanguage.googleapis.com), keyed by x-goog-api-key: Imagen through `:predict`, the Gemini
// image models through `:generateContent` with the image modality.
const GEMINI = "https://generativelanguage.googleapis.com/v1beta/models";
const IMAGEN_RATIOS = ["1:1", "3:4", "4:3", "9:16", "16:9"] as const;

const modelPath = (model: string) => {
  if (!/^[a-z0-9][a-z0-9.-]*$/.test(model)) throw new Error("bad model name");
  return model;
};

export const imagen: Adapter = {
  id: "imagen",
  async submit(req, ctx) {
    return step(async () => {
      const out = await callJson<{ predictions?: { bytesBase64Encoded?: string; mimeType?: string; raiFilteredReason?: string }[] }>(
        ctx,
        "Google Imagen",
        `${GEMINI}/${modelPath(req.model)}:predict`,
        {
          method: "POST",
          headers: { ...json, "x-goog-api-key": ctx.credentials.apiKey ?? "" },
          body: JSON.stringify({
            instances: [{ prompt: req.prompt }],
            parameters: { sampleCount: 1, aspectRatio: nearestRatio(req.aspectRatio, IMAGEN_RATIOS, "1:1") },
          }),
        },
      );
      const images = (out.predictions ?? []).filter((p) => p.bytesBase64Encoded);
      if (!images.length) {
        const filtered = out.predictions?.find((p) => p.raiFilteredReason)?.raiFilteredReason;
        return { state: "failed", error: filtered ? `Google Imagen filtered the prompt: ${filtered.slice(0, 120)}` : "Google Imagen returned no image", retryable: false };
      }
      return {
        state: "done",
        outputs: images.map((p) => ({ kind: "bytes" as const, bytes: fromBase64(p.bytesBase64Encoded!), contentType: p.mimeType ?? "image/png" })),
        usage: usage(images.length, priceOf("imagen", req.model)),
      };
    });
  },
};

interface GeminiPart {
  text?: string;
  inlineData?: { mimeType?: string; data?: string };
}

export const geminiImage: Adapter = {
  id: "gemini-image",
  async submit(req, ctx) {
    return step(async () => {
      const out = await callJson<{ candidates?: { content?: { parts?: GeminiPart[] }; finishReason?: string }[] }>(
        ctx,
        "Gemini image",
        `${GEMINI}/${modelPath(req.model)}:generateContent`,
        {
          method: "POST",
          headers: { ...json, "x-goog-api-key": ctx.credentials.apiKey ?? "" },
          body: JSON.stringify({
            contents: [{ role: "user", parts: [{ text: req.prompt }] }],
            generationConfig: {
              responseModalities: ["TEXT", "IMAGE"],
              imageConfig: { aspectRatio: nearestRatio(req.aspectRatio, ["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"], "1:1") },
            },
          }),
        },
      );
      const parts = out.candidates?.[0]?.content?.parts ?? [];
      const images = parts.filter((p) => p.inlineData?.data);
      if (!images.length) {
        return { state: "failed", error: `Gemini image returned no image (${out.candidates?.[0]?.finishReason ?? "no candidate"})`, retryable: false };
      }
      return {
        state: "done",
        outputs: images.map((p) => ({ kind: "bytes" as const, bytes: fromBase64(p.inlineData!.data!), contentType: p.inlineData!.mimeType ?? "image/png" })),
        usage: usage(images.length, priceOf("imagen", req.model)),
      };
    });
  },
};

// Black Forest Labs: a submit answers an id and a polling URL on a regional host of bfl.ai; the poll's `Ready` holds
// a signed URL of the image, which expires after ten minutes, so the job runner fetches it at once.
const FLUX_RATIOS = ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9", "9:21"] as const;

async function fluxPoll(handle: string, req: GenerateRequest, ctx: AdapterContext): Promise<Step> {
  return step(async () => {
    const url = onHost(handle, "bfl.ai");
    if (!url) return { state: "failed", error: "FLUX gave a polling URL off bfl.ai", retryable: false };
    const out = await callJson<{ status?: string; result?: { sample?: string }; progress?: number | null }>(ctx, "FLUX", url, {
      headers: { accept: "application/json", "x-key": ctx.credentials.apiKey ?? "" },
    });
    switch (out.status) {
      case "Ready": {
        const sample = httpsUrl(out.result?.sample);
        if (!sample) return { state: "failed", error: "FLUX returned no image", retryable: false };
        return { state: "done", outputs: [{ kind: "url", url: sample, contentType: "image/png" }], usage: usage(1, priceOf("flux", req.model)) };
      }
      case "Pending":
        return { state: "pending", handle, progress: typeof out.progress === "number" ? out.progress : null };
      case "Request Moderated":
      case "Content Moderated":
        return { state: "failed", error: `FLUX refused: ${out.status}`, retryable: false };
      default:
        return { state: "failed", error: `FLUX answered ${out.status ?? "no status"}`, retryable: out.status === "Error" };
    }
  });
}

export const flux: Adapter = {
  id: "flux",
  async submit(req, ctx) {
    return step(async () => {
      if (!/^flux-[a-z0-9.-]+$/.test(req.model)) throw new Error("bad model name");
      const out = await callJson<{ id?: string; polling_url?: string }>(ctx, "FLUX", `https://api.bfl.ai/v1/${req.model}`, {
        method: "POST",
        headers: { ...json, accept: "application/json", "x-key": ctx.credentials.apiKey ?? "" },
        body: JSON.stringify({ prompt: req.prompt, aspect_ratio: nearestRatio(req.aspectRatio, FLUX_RATIOS, "1:1"), output_format: "png" }),
      });
      const handle = onHost(out.polling_url, "bfl.ai");
      if (!out.id || !handle) return { state: "failed", error: "FLUX gave no polling URL", retryable: false };
      return { state: "pending", handle, progress: 0 };
    });
  },
  poll: fluxPoll,
};
