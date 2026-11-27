import { createHmac } from "node:crypto";
import { describe, expect, it } from "vitest";
import { ADAPTERS, adapterOf, type AdapterContext, type GenerateRequest, type Step } from "@/lib/connectors/adapters";
import { callBytes, nearestRatio, onHost } from "@/lib/connectors/adapters/http";
import { klingToken } from "@/lib/connectors/adapters/video";
import { ADAPTER_CONNECTORS, ADAPTER_IDS } from "@/lib/connectors/registry";

// Each adapter against hand-written answers in the shape of its provider's public API reference. No network: the
// context's `http` is a recorder that answers from a queue. Every key is an obviously fake string.

const FAKE = "fake-key-123";

interface Seen {
  url: string;
  init: RequestInit;
}

function recorder(...answers: Response[]) {
  const seen: Seen[] = [];
  const http = (async (url: string | URL | Request, init?: RequestInit) => {
    seen.push({ url: String(url), init: init ?? {} });
    const next = answers.shift();
    if (!next) throw new Error("no recorded answer left");
    return next;
  }) as typeof fetch;
  return { http, seen };
}

const ctxOf = (http: typeof fetch, credentials: Record<string, string> = { apiKey: FAKE }): AdapterContext => ({ credentials, http, now: () => 1_750_000_000_000 });
const headersOf = (s: Seen) => (s.init.headers ?? {}) as Record<string, string>;
const bodyOf = (s: Seen) => JSON.parse(String(s.init.body)) as Record<string, unknown>;
const b64 = Buffer.from([1, 2, 3, 4]).toString("base64");

function done(s: Step) {
  if (s.state !== "done") throw new Error(`expected done, got ${JSON.stringify(s)}`);
  return s;
}
function pending(s: Step) {
  if (s.state !== "pending") throw new Error(`expected pending, got ${JSON.stringify(s)}`);
  return s;
}
function failed(s: Step) {
  if (s.state !== "failed") throw new Error(`expected failed, got ${JSON.stringify(s)}`);
  return s;
}

describe("the adapter table", () => {
  it("has one adapter per provider API, and every registry model names one", () => {
    expect(Object.keys(ADAPTERS).sort()).toEqual([...ADAPTER_IDS].sort());
    for (const id of ADAPTER_IDS) expect(adapterOf(id).id).toBe(id);
    for (const c of ADAPTER_CONNECTORS) for (const m of c.models) expect(ADAPTERS[m.adapter]).toBeDefined();
  });

  it("gives every long connector a poll, and every webhook connector a webhook reader", () => {
    for (const c of ADAPTER_CONNECTORS) {
      for (const m of c.models) {
        if (c.long) expect(ADAPTERS[m.adapter].poll, m.adapter).toBeTypeOf("function");
        if (c.webhook) expect(ADAPTERS[m.adapter].webhook, m.adapter).toBeTypeOf("function");
      }
    }
  });
});

describe("image adapters", () => {
  it("Firefly: an IMS token, then generate with the client id and model version", async () => {
    const { http, seen } = recorder(
      Response.json({ access_token: "fake-ims-token", token_type: "bearer", expires_in: 86399 }),
      Response.json({ size: { width: 2688, height: 1536 }, outputs: [{ seed: 42, image: { url: "https://pre-signed-firefly-prod.s3.amazonaws.com/images/out.jpg" } }], contentClass: "photo" }),
    );
    const s = done(await ADAPTERS.firefly.submit({ model: "image4_standard", prompt: "a lantern", aspectRatio: "16:9" }, ctxOf(http, { clientId: "fake-client", clientSecret: "fake-secret" })));
    expect(seen[0]!.url).toBe("https://ims-na1.adobelogin.com/ims/token/v3");
    const form = new URLSearchParams(String(seen[0]!.init.body));
    expect(form.get("grant_type")).toBe("client_credentials");
    expect(form.get("client_id")).toBe("fake-client");
    expect(form.get("scope")).toContain("firefly_api");
    expect(seen[1]!.url).toBe("https://firefly-api.adobe.io/v3/images/generate");
    expect(headersOf(seen[1]!)).toMatchObject({ Authorization: "Bearer fake-ims-token", "x-api-key": "fake-client", "x-model-version": "image4_standard" });
    expect(bodyOf(seen[1]!)).toEqual({ prompt: "a lantern", numVariations: 1, size: { width: 2688, height: 1536 }, contentClass: "photo" });
    expect(s.outputs).toEqual([{ kind: "url", url: "https://pre-signed-firefly-prod.s3.amazonaws.com/images/out.jpg", contentType: "image/jpeg" }]);
    expect(s.usage).toEqual({ units: 1, costUsd: 0.04 });
    for (const x of seen) expect(x.init.redirect).toBe("error");
  });

  it("gpt-image: base64 images and a cost from the tokens used", async () => {
    const { http, seen } = recorder(Response.json({ created: 1, data: [{ b64_json: b64 }], usage: { input_tokens: 50, output_tokens: 4160, total_tokens: 4210 } }));
    const s = done(await ADAPTERS["openai-image"].submit({ model: "gpt-image-1", prompt: "a lantern", aspectRatio: "16:9" }, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://api.openai.com/v1/images/generations");
    expect(headersOf(seen[0]!).Authorization).toBe(`Bearer ${FAKE}`);
    expect(bodyOf(seen[0]!)).toEqual({ model: "gpt-image-1", prompt: "a lantern", n: 1, size: "1536x1024" });
    expect(s.outputs[0]).toMatchObject({ kind: "bytes", contentType: "image/png" });
    expect([...(s.outputs[0] as { bytes: Uint8Array }).bytes]).toEqual([1, 2, 3, 4]);
    expect(s.usage.costUsd).toBe(Math.round(((50 * 5 + 4160 * 40) / 1e6) * 10_000) / 10_000);
  });

  it("Imagen: predict with the Gemini API key, and a filtered prompt fails without retry", async () => {
    const { http, seen } = recorder(
      Response.json({ predictions: [{ bytesBase64Encoded: b64, mimeType: "image/png" }] }),
      Response.json({ predictions: [{ raiFilteredReason: "The prompt violates the usage guidelines." }] }),
    );
    const ok = done(await ADAPTERS.imagen.submit({ model: "imagen-4.0-generate-001", prompt: "a lantern", aspectRatio: "4:5" }, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://generativelanguage.googleapis.com/v1beta/models/imagen-4.0-generate-001:predict");
    expect(headersOf(seen[0]!)["x-goog-api-key"]).toBe(FAKE);
    expect(bodyOf(seen[0]!)).toEqual({ instances: [{ prompt: "a lantern" }], parameters: { sampleCount: 1, aspectRatio: "3:4" } });
    expect(ok.outputs).toHaveLength(1);
    const no = failed(await ADAPTERS.imagen.submit({ model: "imagen-4.0-generate-001", prompt: "x" }, ctxOf(http)));
    expect(no.error).toContain("filtered");
    expect(no.retryable).toBe(false);
  });

  it("Imagen refuses a model name that would leave the path", async () => {
    const { http, seen } = recorder();
    const s = failed(await ADAPTERS.imagen.submit({ model: "../files", prompt: "x" }, ctxOf(http)));
    expect(s.error).toBe("bad model name");
    expect(seen).toHaveLength(0);
  });

  it("Gemini image: generateContent with the image modality, inline data out", async () => {
    const { http, seen } = recorder(
      Response.json({ candidates: [{ content: { role: "model", parts: [{ text: "Here it is." }, { inlineData: { mimeType: "image/png", data: b64 } }] }, finishReason: "STOP" }] }),
    );
    const s = done(await ADAPTERS["gemini-image"].submit({ model: "gemini-2.5-flash-image", prompt: "a lantern", aspectRatio: "9:16" }, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-image:generateContent");
    const body = bodyOf(seen[0]!) as { contents: unknown; generationConfig: { responseModalities: string[]; imageConfig: { aspectRatio: string } } };
    expect(body.contents).toEqual([{ role: "user", parts: [{ text: "a lantern" }] }]);
    expect(body.generationConfig.responseModalities).toEqual(["TEXT", "IMAGE"]);
    expect(body.generationConfig.imageConfig.aspectRatio).toBe("9:16");
    expect(s.outputs).toHaveLength(1);
  });

  it("FLUX: submit answers a polling URL on bfl.ai, then Pending, then Ready", async () => {
    const poll = "https://api.eu1.bfl.ai/v1/get_result?id=abc-123";
    const { http, seen } = recorder(
      Response.json({ id: "abc-123", polling_url: poll }),
      Response.json({ id: "abc-123", status: "Pending", progress: 0.4 }),
      Response.json({ id: "abc-123", status: "Ready", result: { sample: "https://delivery-eu1.bfl.ai/results/abc/sample.png" } }),
    );
    const req: GenerateRequest = { model: "flux-pro-1.1", prompt: "a lantern", aspectRatio: "16:9" };
    const p = pending(await ADAPTERS.flux.submit(req, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://api.bfl.ai/v1/flux-pro-1.1");
    expect(headersOf(seen[0]!)["x-key"]).toBe(FAKE);
    expect(bodyOf(seen[0]!)).toEqual({ prompt: "a lantern", aspect_ratio: "16:9", output_format: "png" });
    expect(p.handle).toBe(poll);
    expect(pending(await ADAPTERS.flux.poll!(p.handle, req, ctxOf(http))).progress).toBe(0.4);
    const d = done(await ADAPTERS.flux.poll!(p.handle, req, ctxOf(http)));
    expect(seen[2]!.url).toBe(poll);
    expect(d.outputs).toEqual([{ kind: "url", url: "https://delivery-eu1.bfl.ai/results/abc/sample.png", contentType: "image/png" }]);
  });

  it("FLUX: a polling URL off bfl.ai never gets the key, and moderation is final", async () => {
    const { http, seen } = recorder(Response.json({ id: "x", polling_url: "https://evil.example.com/poll" }), Response.json({ status: "Content Moderated" }), Response.json({ status: "Error" }));
    expect(failed(await ADAPTERS.flux.submit({ model: "flux-pro-1.1", prompt: "x" }, ctxOf(http))).error).toBe("FLUX gave no polling URL");
    expect(failed(await ADAPTERS.flux.poll!("https://evil.example.com/poll", { model: "flux-pro-1.1", prompt: "x" }, ctxOf(http))).retryable).toBe(false);
    expect(seen).toHaveLength(1);
    const req = { model: "flux-pro-1.1", prompt: "x" };
    expect(failed(await ADAPTERS.flux.poll!("https://api.bfl.ai/v1/get_result?id=x", req, ctxOf(http))).retryable).toBe(false);
    expect(failed(await ADAPTERS.flux.poll!("https://api.bfl.ai/v1/get_result?id=x", req, ctxOf(http))).retryable).toBe(true);
  });
});

describe("video adapters", () => {
  it("Veo: predictLongRunning answers an operation, the poll reads its samples and passes the key on download", async () => {
    const op = "models/veo-3.0-generate-001/operations/abc123";
    const { http, seen } = recorder(
      Response.json({ name: op }),
      Response.json({ name: op, done: false }),
      Response.json({ name: op, done: true, response: { "@type": "type.googleapis.com/google.ai.generativelanguage.v1beta.PredictLongRunningResponse", generateVideoResponse: { generatedSamples: [{ video: { uri: "https://generativelanguage.googleapis.com/v1beta/files/f1:download?alt=media" } }] } } }),
    );
    const req: GenerateRequest = { model: "veo-3.0-generate-001", prompt: "a lantern at dusk", aspectRatio: "9:16" };
    const p = pending(await ADAPTERS.veo.submit(req, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://generativelanguage.googleapis.com/v1beta/models/veo-3.0-generate-001:predictLongRunning");
    expect(bodyOf(seen[0]!)).toEqual({ instances: [{ prompt: "a lantern at dusk" }], parameters: { aspectRatio: "9:16" } });
    expect(p.handle).toBe(op);
    pending(await ADAPTERS.veo.poll!(op, req, ctxOf(http)));
    expect(seen[1]!.url).toBe(`https://generativelanguage.googleapis.com/v1beta/${op}`);
    const d = done(await ADAPTERS.veo.poll!(op, req, ctxOf(http)));
    expect(d.outputs[0]).toMatchObject({ kind: "url", contentType: "video/mp4", headers: { "x-goog-api-key": FAKE } });
    expect(d.usage).toEqual({ units: 8, costUsd: 3.2 });
  });

  it("Veo: a filtered video fails, and a handle that is not an operation is never fetched", async () => {
    const op = "models/veo-3.0-generate-001/operations/abc123";
    const { http, seen } = recorder(Response.json({ name: op, done: true, response: { generateVideoResponse: { raiMediaFilteredReasons: ["Unsafe content."] } } }));
    expect(failed(await ADAPTERS.veo.poll!(op, { model: "veo-3.0-generate-001", prompt: "x" }, ctxOf(http))).error).toContain("filtered");
    expect(failed(await ADAPTERS.veo.poll!("../../files", { model: "veo-3.0-generate-001", prompt: "x" }, ctxOf(http))).error).toBe("not a Veo operation");
    expect(seen).toHaveLength(1);
  });

  it("Runway: text_to_video with the version header, then the task's output", async () => {
    const { http, seen } = recorder(
      Response.json({ id: "17f20503-6c24-4c16-946b-35dbbce2af2f" }),
      Response.json({ id: "17f20503-6c24-4c16-946b-35dbbce2af2f", status: "RUNNING", progress: 0.5 }),
      Response.json({ id: "17f20503-6c24-4c16-946b-35dbbce2af2f", status: "SUCCEEDED", output: ["https://dnznrvs05pmza.cloudfront.net/out.mp4"] }),
    );
    const req: GenerateRequest = { model: "veo3.1_fast", prompt: "a lantern", aspectRatio: "16:9" };
    const p = pending(await ADAPTERS.runway.submit(req, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://api.dev.runwayml.com/v1/text_to_video");
    expect(headersOf(seen[0]!)).toMatchObject({ Authorization: `Bearer ${FAKE}`, "X-Runway-Version": "2024-11-06" });
    expect(bodyOf(seen[0]!)).toEqual({ model: "veo3.1_fast", promptText: "a lantern", ratio: "1280:720", duration: 8 });
    expect(pending(await ADAPTERS.runway.poll!(p.handle, req, ctxOf(http))).progress).toBe(0.5);
    expect(seen[1]!.url).toBe("https://api.dev.runwayml.com/v1/tasks/17f20503-6c24-4c16-946b-35dbbce2af2f");
    const d = done(await ADAPTERS.runway.poll!(p.handle, req, ctxOf(http)));
    expect(d.outputs).toEqual([{ kind: "url", url: "https://dnznrvs05pmza.cloudfront.net/out.mp4", contentType: "video/mp4" }]);
    expect(d.usage).toEqual({ units: 8, costUsd: 1.2 });
  });

  it("Runway: Gen-4 Turbo needs an image and calls image_to_video; an internal failure may be retried", async () => {
    const { http, seen } = recorder(Response.json({ id: "task-1" }), Response.json({ status: "FAILED", failure: "Internal error", failureCode: "INTERNAL.BAD_OUTPUT" }));
    expect(failed(await ADAPTERS.runway.submit({ model: "gen4_turbo", prompt: "x" }, ctxOf(http))).retryable).toBe(false);
    expect(seen).toHaveLength(0);
    const req: GenerateRequest = { model: "gen4_turbo", prompt: "x", imageUrl: "https://cdn.example.com/first.png", durationS: 10, aspectRatio: "9:16" };
    pending(await ADAPTERS.runway.submit(req, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://api.dev.runwayml.com/v1/image_to_video");
    expect(bodyOf(seen[0]!)).toEqual({ model: "gen4_turbo", promptImage: "https://cdn.example.com/first.png", promptText: "x", ratio: "720:1280", duration: 10 });
    expect(failed(await ADAPTERS.runway.poll!("task-1", req, ctxOf(http))).retryable).toBe(true);
  });

  it("klingToken is an HS256 JWT of the access key, signed with the secret key", () => {
    const token = klingToken("fake-access", "fake-secret", 1_750_000_000_000);
    const [head, body, sig] = token.split(".");
    expect(JSON.parse(Buffer.from(head!, "base64url").toString())).toEqual({ alg: "HS256", typ: "JWT" });
    expect(JSON.parse(Buffer.from(body!, "base64url").toString())).toEqual({ iss: "fake-access", exp: 1_750_000_000 + 1800, nbf: 1_750_000_000 - 5 });
    expect(sig).toBe(createHmac("sha256", "fake-secret").update(`${head}.${body}`).digest("base64url"));
  });

  it("Kling: text2video with a callback, the poll and the webhook read the same task", async () => {
    const creds = { accessKey: "fake-access", secretKey: "fake-secret" };
    const succeed = { task_id: "CjhhK2dqH1AAAAAAAkF5ow", task_status: "succeed", task_result: { videos: [{ id: "v1", url: "https://cdn.klingai.com/out.mp4", duration: "5" }] } };
    const { http, seen } = recorder(
      Response.json({ code: 0, message: "SUCCEED", request_id: "r1", data: { task_id: "CjhhK2dqH1AAAAAAAkF5ow", task_status: "submitted" } }),
      Response.json({ code: 0, message: "SUCCEED", request_id: "r2", data: succeed }),
    );
    const req: GenerateRequest = { model: "kling-v2-1-master", prompt: "a lantern", aspectRatio: "1:1", webhookUrl: "https://app.example.com/api/webhooks/connectors/j1?token=t" };
    const p = pending(await ADAPTERS.kling.submit(req, ctxOf(http, creds)));
    expect(seen[0]!.url).toBe("https://api-singapore.klingai.com/v1/videos/text2video");
    expect(headersOf(seen[0]!).Authorization).toBe(`Bearer ${klingToken("fake-access", "fake-secret", 1_750_000_000_000)}`);
    expect(bodyOf(seen[0]!)).toEqual({ model_name: "kling-v2-1-master", prompt: "a lantern", duration: "5", aspect_ratio: "1:1", callback_url: req.webhookUrl });
    const d = done(await ADAPTERS.kling.poll!(p.handle, req, ctxOf(http, creds)));
    expect(seen[1]!.url).toBe("https://api-singapore.klingai.com/v1/videos/text2video/CjhhK2dqH1AAAAAAAkF5ow");
    expect(d.outputs).toEqual([{ kind: "url", url: "https://cdn.klingai.com/out.mp4", contentType: "video/mp4" }]);
    const hook = ADAPTERS.kling.webhook!(succeed, req);
    expect(hook?.handle).toBe("CjhhK2dqH1AAAAAAAkF5ow");
    expect(hook?.step.state).toBe("done");
    expect(ADAPTERS.kling.webhook!({ task_id: "t2", task_status: "failed", task_status_msg: "risk control" }, req)?.step).toMatchObject({ state: "failed", retryable: false });
    expect(ADAPTERS.kling.webhook!({ nope: true }, req)).toBeNull();
  });

  it("Kling: a non-zero code on HTTP 200 is a refusal, a rate limit may be retried", async () => {
    const creds = { accessKey: "fake-access", secretKey: "fake-secret" };
    const { http } = recorder(Response.json({ code: 1102, message: "Account balance not enough" }), Response.json({ code: 1302, message: "rate limit" }));
    const req = { model: "kling-v2-1-master", prompt: "x" };
    const a = failed(await ADAPTERS.kling.submit(req, ctxOf(http, creds)));
    expect(a.error).toContain("1102");
    expect(a.retryable).toBe(false);
    expect(failed(await ADAPTERS.kling.submit(req, ctxOf(http, creds))).retryable).toBe(true);
  });

  it("Luma: a generation with a callback, then completed with its video", async () => {
    const { http, seen } = recorder(
      Response.json({ id: "8a5d1f0e-0c43-4f6b-9b77-1e3f6f6b2a10", state: "queued", failure_reason: null, assets: null }),
      Response.json({ id: "8a5d1f0e-0c43-4f6b-9b77-1e3f6f6b2a10", state: "completed", assets: { video: "https://storage.cdn-luma.com/out.mp4" } }),
    );
    const req: GenerateRequest = { model: "ray-2", prompt: "a lantern", durationS: 9, aspectRatio: "21:9", webhookUrl: "https://app.example.com/hook" };
    const p = pending(await ADAPTERS.luma.submit(req, ctxOf(http)));
    expect(p.progress).toBe(0);
    expect(seen[0]!.url).toBe("https://api.lumalabs.ai/dream-machine/v1/generations");
    expect(bodyOf(seen[0]!)).toEqual({ prompt: "a lantern", model: "ray-2", aspect_ratio: "21:9", duration: "9s", resolution: "720p", callback_url: "https://app.example.com/hook" });
    const d = done(await ADAPTERS.luma.poll!(p.handle, req, ctxOf(http)));
    expect(seen[1]!.url).toBe("https://api.lumalabs.ai/dream-machine/v1/generations/8a5d1f0e-0c43-4f6b-9b77-1e3f6f6b2a10");
    expect(d.usage).toEqual({ units: 9, costUsd: 1.44 });
    expect(ADAPTERS.luma.webhook!({ id: "g1", state: "dreaming" }, req)?.step.state).toBe("pending");
    expect(ADAPTERS.luma.webhook!({ id: "g1", state: "failed", failure_reason: "moderation" }, req)?.step).toMatchObject({ state: "failed" });
  });
});

describe("voice adapters", () => {
  it("Gemini TTS: wraps the PCM answer in a WAV, picks the voice by name and prices the real characters", async () => {
    const pcm = Buffer.from([1, 0, 2, 0, 3, 0]).toString("base64");
    const { http, seen } = recorder(Response.json({ candidates: [{ content: { parts: [{ inlineData: { data: pcm, mimeType: "audio/L16;codec=pcm;rate=24000" } }] } }] }));
    const text = "Xin chào các bạn";
    const s = done(await ADAPTERS["gemini-tts"].submit({ model: "gemini-3.8-flash-tts", prompt: text, voice: "puck" }, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-tts:generateContent");
    expect(headersOf(seen[0]!)["x-goog-api-key"]).toBe(FAKE);
    const body = bodyOf(seen[0]!) as { contents: { parts: { text: string }[] }[]; generationConfig: { responseModalities: string[]; speechConfig: unknown } };
    expect(body.contents[0]!.parts[0]!.text).toBe(text);
    expect(body.generationConfig.responseModalities).toEqual(["AUDIO"]);
    expect(body.generationConfig.speechConfig).toEqual({ voiceConfig: { prebuiltVoiceConfig: { voiceName: "Puck" } } });
    const out = s.outputs[0]!;
    expect(out).toMatchObject({ kind: "bytes", contentType: "audio/wav" });
    const bytes = (out as { bytes: Uint8Array }).bytes;
    expect(Buffer.from(bytes.slice(0, 4)).toString()).toBe("RIFF");
    expect(bytes.length).toBe(44 + 6);
    expect(s.usage).toEqual({ units: 16, costUsd: 0.0003 });
  });

  it("Gemini TTS: a voice it does not have falls back to Kore, an answer without audio is a failure", async () => {
    const { http, seen } = recorder(Response.json({ candidates: [{ finishReason: "OTHER" }] }));
    expect(failed(await ADAPTERS["gemini-tts"].submit({ model: "gemini-3.8-flash-tts", prompt: "x", voice: "warm, female, vi-VN" }, ctxOf(http))).error).toBe("Gemini TTS returned no audio (OTHER)");
    expect(JSON.stringify(bodyOf(seen[0]!))).toContain('"voiceName":"Kore"');
  });

  it("Lyria: the clip comes back inline and costs its price per clip", async () => {
    const { http, seen } = recorder(Response.json({ candidates: [{ content: { parts: [{ text: "ok" }, { inlineData: { data: Buffer.from("ID3").toString("base64"), mimeType: "audio/mpeg" } }] } }] }));
    const s = done(await ADAPTERS.lyria.submit({ model: "lyria-3.5", prompt: "calm piano bed, 30 seconds" }, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://generativelanguage.googleapis.com/v1beta/models/lyria-3.5:generateContent");
    expect(s.outputs[0]).toMatchObject({ kind: "bytes", contentType: "audio/mpeg" });
    expect(s.usage).toEqual({ units: 1, costUsd: 0.08 });
    const empty = recorder(Response.json({ candidates: [{ content: { parts: [{ text: "no" }] }, finishReason: "SAFETY" }] }));
    expect(failed(await ADAPTERS.lyria.submit({ model: "lyria-3-clip-preview", prompt: "x" }, ctxOf(empty.http))).error).toBe("Lyria returned no audio (SAFETY)");
  });

  it("ElevenLabs: the audio comes back in the body", async () => {
    const { http, seen } = recorder(new Response(new Uint8Array([73, 68, 51]), { headers: { "content-type": "audio/mpeg" } }));
    const s = done(await ADAPTERS.elevenlabs.submit({ model: "eleven_v4", prompt: "Xin chao" }, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://api.elevenlabs.io/v1/text-to-speech/21m00Tcm4TlvDq8ikWAM?output_format=mp3_44100_128");
    expect(headersOf(seen[0]!)["xi-api-key"]).toBe(FAKE);
    expect(bodyOf(seen[0]!)).toEqual({ text: "Xin chao", model_id: "eleven_v4" });
    expect(s.outputs[0]).toMatchObject({ kind: "bytes", contentType: "audio/mpeg" });
    // 8 characters of 1,000 at 0.18 a thousand: the real length, not a whole thousand.
    expect(s.usage).toEqual({ units: 8, costUsd: 0.0014 });
  });

  it("ElevenLabs: a voice name such as Kore is not an id, so the default voice is used", async () => {
    const { http, seen } = recorder(new Response(new Uint8Array([73]), { headers: { "content-type": "audio/mpeg" } }));
    done(await ADAPTERS.elevenlabs.submit({ model: "eleven_v4", prompt: "Xin chao", voice: "Kore" }, ctxOf(http)));
    expect(seen[0]!.url).toContain("/text-to-speech/21m00Tcm4TlvDq8ikWAM?");
  });

  it("ElevenLabs: a JSON answer is a refusal, with the key stripped from its words", async () => {
    const { http } = recorder(Response.json({ detail: { status: "invalid_api_key" }, message: `key ${FAKE} is not valid` }, { status: 401 }));
    const s = failed(await ADAPTERS.elevenlabs.submit({ model: "eleven_v4", prompt: "x" }, ctxOf(http)));
    expect(s.error).toBe("ElevenLabs answered 401: key [key] is not valid");
    expect(s.error).not.toContain(FAKE);
    expect(s.retryable).toBe(false);
  });

  it("FPT.AI: the text as the body, an async URL on fpt.ai, 404 until the MP3 is there", async () => {
    const url = "https://file01.fpt.ai/text2speech-v5/short/2025-01-01/banmai.0.abc.mp3";
    const { http, seen } = recorder(
      Response.json({ async: url, error: 0, message: "The content will be returned after a few seconds under the async link.", request_id: "abc" }),
      new Response("", { status: 404 }),
      new Response(new Uint8Array([73, 68, 51]), { headers: { "content-type": "audio/mpeg" } }),
    );
    const req: GenerateRequest = { model: "tts-v5", prompt: "Xin chao", voice: "leminh" };
    const p = pending(await ADAPTERS["fpt-tts"].submit(req, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://api.fpt.ai/hmi/tts/v5");
    expect(headersOf(seen[0]!)).toMatchObject({ "api-key": FAKE, voice: "leminh", format: "mp3" });
    expect(seen[0]!.init.body).toBe("Xin chao");
    expect(p.handle).toBe(url);
    pending(await ADAPTERS["fpt-tts"].poll!(url, req, ctxOf(http)));
    const d = done(await ADAPTERS["fpt-tts"].poll!(url, req, ctxOf(http)));
    expect(d.outputs[0]).toMatchObject({ kind: "bytes", contentType: "audio/mpeg" });
  });

  it("FPT.AI: a non-zero error is a refusal, an unknown voice falls back to banmai", async () => {
    const { http, seen } = recorder(Response.json({ error: 1, message: "Invalid API key" }));
    expect(failed(await ADAPTERS["fpt-tts"].submit({ model: "tts-v5", prompt: "x", voice: "nobody" }, ctxOf(http))).error).toContain("FPT.AI refused (1)");
    expect(headersOf(seen[0]!).voice).toBe("banmai");
  });

  it("Viettel AI: the token in the body, MP3 asked for", async () => {
    const { http, seen } = recorder(new Response(new Uint8Array([73, 68, 51]), { headers: { "content-type": "audio/mpeg" } }));
    done(await ADAPTERS["viettel-tts"].submit({ model: "speech_synthesis", prompt: "Xin chao", voice: "hcm-diemmy" }, ctxOf(http, { token: "fake-token-123" })));
    expect(seen[0]!.url).toBe("https://viettelai.vn/tts/speech_synthesis");
    expect(bodyOf(seen[0]!)).toEqual({ text: "Xin chao", voice: "hcm-diemmy", speed: 1, tts_return_option: 3, token: "fake-token-123", without_filter: false });
  });
});

describe("aggregators", () => {
  it("fal.ai: the queue's response URL is the handle, status then result", async () => {
    const responseUrl = "https://queue.fal.run/fal-ai/flux/requests/764cabcf-b745-4b3e-ae38-1200304cf45b";
    const { http, seen } = recorder(
      Response.json({ request_id: "764cabcf-b745-4b3e-ae38-1200304cf45b", response_url: responseUrl, status_url: `${responseUrl}/status`, cancel_url: `${responseUrl}/cancel` }),
      Response.json({ status: "IN_QUEUE", queue_position: 2 }),
      Response.json({ status: "COMPLETED" }),
      Response.json({ images: [{ url: "https://v3.fal.media/files/out.jpg", content_type: "image/jpeg" }], seed: 1 }),
    );
    const req: GenerateRequest = { model: "fal-ai/flux/dev", prompt: "a lantern", aspectRatio: "16:9", webhookUrl: "https://app.example.com/hook" };
    const p = pending(await ADAPTERS.fal.submit(req, ctxOf(http)));
    expect(seen[0]!.url).toBe(`https://queue.fal.run/fal-ai/flux/dev?fal_webhook=${encodeURIComponent("https://app.example.com/hook")}`);
    expect(headersOf(seen[0]!).Authorization).toBe(`Key ${FAKE}`);
    expect(bodyOf(seen[0]!)).toEqual({ prompt: "a lantern", num_images: 1, image_size: "landscape_16_9" });
    expect(p.handle).toBe(responseUrl);
    pending(await ADAPTERS.fal.poll!(p.handle, req, ctxOf(http)));
    expect(seen[1]!.url).toBe(`${responseUrl}/status`);
    const d = done(await ADAPTERS.fal.poll!(p.handle, req, ctxOf(http)));
    expect(seen[3]!.url).toBe(responseUrl);
    expect(d.outputs).toEqual([{ kind: "url", url: "https://v3.fal.media/files/out.jpg", contentType: "image/jpeg" }]);
  });

  it("fal.ai: a video model gets a video input, the webhook reads OK and ERROR", async () => {
    const { http, seen } = recorder(Response.json({ request_id: "r1", response_url: "https://queue.fal.run/fal-ai/kling-video/requests/r1" }));
    const req: GenerateRequest = { model: "fal-ai/kling-video/v2.1/standard/text-to-video", prompt: "a lantern", durationS: 10 };
    pending(await ADAPTERS.fal.submit(req, ctxOf(http)));
    expect(bodyOf(seen[0]!)).toEqual({ prompt: "a lantern", duration: "10", aspect_ratio: "16:9" });
    const ok = ADAPTERS.fal.webhook!({ request_id: "r1", gateway_request_id: "r1", status: "OK", payload: { video: { url: "https://v3.fal.media/files/out.mp4" } } }, req);
    expect(ok?.step).toMatchObject({ state: "done", outputs: [{ kind: "url", url: "https://v3.fal.media/files/out.mp4", contentType: "video/mp4" }] });
    expect(ADAPTERS.fal.webhook!({ request_id: "r1", status: "ERROR", error: "Invalid status code: 422" }, req)?.step).toMatchObject({ state: "failed", retryable: false });
  });

  it("fal.ai: a response URL off fal.run is refused before any call", async () => {
    const { http, seen } = recorder();
    expect(failed(await ADAPTERS.fal.poll!("https://evil.example.com/r1", { model: "fal-ai/flux/dev", prompt: "x" }, ctxOf(http))).retryable).toBe(false);
    expect(seen).toHaveLength(0);
  });

  it("Replicate: an official model's predictions endpoint with a completed webhook, then the prediction", async () => {
    const { http, seen } = recorder(
      Response.json({ id: "gm3qorzdhgbfurvjtvhg6dckhu", model: "black-forest-labs/flux-schnell", status: "starting", output: null, urls: { get: "https://api.replicate.com/v1/predictions/gm3qorzdhgbfurvjtvhg6dckhu" } }),
      Response.json({ id: "gm3qorzdhgbfurvjtvhg6dckhu", status: "succeeded", output: ["https://replicate.delivery/xezq/out-0.webp"] }),
    );
    const req: GenerateRequest = { model: "black-forest-labs/flux-schnell", prompt: "a lantern", aspectRatio: "4:5", webhookUrl: "https://app.example.com/hook" };
    const p = pending(await ADAPTERS.replicate.submit(req, ctxOf(http)));
    expect(seen[0]!.url).toBe("https://api.replicate.com/v1/models/black-forest-labs/flux-schnell/predictions");
    expect(headersOf(seen[0]!).Authorization).toBe(`Bearer ${FAKE}`);
    expect(bodyOf(seen[0]!)).toEqual({ input: { prompt: "a lantern", aspect_ratio: "4:5", num_outputs: 1 }, webhook: "https://app.example.com/hook", webhook_events_filter: ["completed"] });
    const d = done(await ADAPTERS.replicate.poll!(p.handle, req, ctxOf(http)));
    expect(seen[1]!.url).toBe("https://api.replicate.com/v1/predictions/gm3qorzdhgbfurvjtvhg6dckhu");
    expect(d.outputs).toEqual([{ kind: "url", url: "https://replicate.delivery/xezq/out-0.webp", contentType: "image/webp" }]);
    expect(ADAPTERS.replicate.webhook!({ id: "abc", status: "failed", error: "NSFW content detected" }, req)?.step).toMatchObject({ state: "failed" });
    expect(ADAPTERS.replicate.webhook!("not an object", req)).toBeNull();
  });
});

describe("what the adapters share", () => {
  it("a 429 or a 5xx may be retried, a 4xx may not, a network error may", async () => {
    const req = { model: "gpt-image-1", prompt: "x" };
    const { http } = recorder(
      Response.json({ error: { message: "Rate limit reached" } }, { status: 429 }),
      Response.json({ error: { message: "Server error" } }, { status: 503 }),
      Response.json({ error: { message: "Invalid size" } }, { status: 400 }),
    );
    const a = failed(await ADAPTERS["openai-image"].submit(req, ctxOf(http)));
    expect(a).toEqual({ state: "failed", error: "OpenAI answered 429: Rate limit reached", retryable: true });
    expect(failed(await ADAPTERS["openai-image"].submit(req, ctxOf(http))).retryable).toBe(true);
    expect(failed(await ADAPTERS["openai-image"].submit(req, ctxOf(http))).retryable).toBe(false);
    const broken = (async () => {
      throw new TypeError("fetch failed");
    }) as typeof fetch;
    expect(failed(await ADAPTERS["openai-image"].submit(req, ctxOf(broken)))).toEqual({ state: "failed", error: "fetch failed", retryable: true });
  });

  it("never repeats a credential value in an error, whatever field it hides in", async () => {
    const creds = { clientId: "fake-client-777", clientSecret: "fake-secret-888" };
    const { http } = recorder(Response.json({ error: "invalid_client", error_description: "x", message: "bad" }, { status: 400 }));
    const s = failed(await ADAPTERS.firefly.submit({ model: "image4_standard", prompt: "x" }, ctxOf(http, creds)));
    expect(s.error).toBe("Adobe IMS answered 400: invalid_client");
    const { http: http2 } = recorder(Response.json({ error: { message: "client fake-client-777 with secret fake-secret-888 refused" } }, { status: 401 }));
    const t = failed(await ADAPTERS.firefly.submit({ model: "image4_standard", prompt: "x" }, ctxOf(http2, creds)));
    expect(t.error).toBe("Adobe IMS answered 401: client [key] with secret [key] refused");
  });

  it("onHost keeps https URLs on the host or its subdomains only", () => {
    expect(onHost("https://api.eu1.bfl.ai/v1/get_result?id=1", "bfl.ai")).toBe("https://api.eu1.bfl.ai/v1/get_result?id=1");
    expect(onHost("https://bfl.ai/x", "bfl.ai")).toBe("https://bfl.ai/x");
    expect(onHost("http://api.bfl.ai/x", "bfl.ai")).toBeNull();
    expect(onHost("https://bfl.ai.evil.example.com/x", "bfl.ai")).toBeNull();
    expect(onHost("https://evilbfl.ai/x", "bfl.ai")).toBeNull();
    expect(onHost(42, "bfl.ai")).toBeNull();
    expect(onHost("not a url", "bfl.ai")).toBeNull();
  });

  it("callBytes reads a JSON answer on a 200 as a refusal", async () => {
    const { http } = recorder(Response.json({ message: "voice not found" }));
    await expect(callBytes(ctxOf(http), "Viettel AI", "https://viettelai.vn/tts/speech_synthesis", { method: "POST" })).rejects.toMatchObject({
      status: 422,
      message: "Viettel AI answered 422: voice not found",
      retryable: false,
    });
  });

  it("nearestRatio maps a ratio to the closest the provider takes", () => {
    expect(nearestRatio("4:5", ["1:1", "16:9", "9:16"], "1:1")).toBe("1:1");
    expect(nearestRatio("21:9", ["1:1", "16:9", "9:16"], "1:1")).toBe("16:9");
    expect(nearestRatio(undefined, ["1:1"], "1:1")).toBe("1:1");
    expect(nearestRatio("junk", ["1:1", "16:9"], "16:9")).toBe("16:9");
  });
});
