import { callBytes, callJson, onHost, priceOf, step, usage } from "./http";
import { ProviderError, type Adapter } from "./types";

// The voice adapters: ElevenLabs text to speech, FPT.AI TTS v5 and Viettel AI TTS. Cost is per 1,000 characters.

const kchars = (text: string) => Math.max(1, Math.ceil(text.length / 1000));

// ElevenLabs: POST /v1/text-to-speech/{voice_id} answers the audio itself.
const ELEVEN_DEFAULT_VOICE = "21m00Tcm4TlvDq8ikWAM";

export const elevenlabs: Adapter = {
  id: "elevenlabs",
  async submit(req, ctx) {
    return step(async () => {
      const voice = req.voice && /^[A-Za-z0-9]+$/.test(req.voice) ? req.voice : ELEVEN_DEFAULT_VOICE;
      const audio = await callBytes(ctx, "ElevenLabs", `https://api.elevenlabs.io/v1/text-to-speech/${voice}?output_format=mp3_44100_128`, {
        method: "POST",
        headers: { "Content-Type": "application/json", accept: "audio/mpeg", "xi-api-key": ctx.credentials.apiKey ?? "" },
        body: JSON.stringify({ text: req.prompt, model_id: req.model }),
      });
      return { state: "done", outputs: [{ kind: "bytes", ...audio }], usage: usage(kchars(req.prompt), priceOf("elevenlabs", req.model)) };
    });
  },
};

// FPT.AI TTS v5: POST the text as the body with the voice in a header; the answer is a URL under `async` on
// fpt.ai where the MP3 appears once synthesis ends (404 until then).
const FPT_VOICES = ["banmai", "thuminh", "myan", "giahuy", "lannhi", "leminh", "minhquang", "linhsan", "ngoclam"];

export const fptTts: Adapter = {
  id: "fpt-tts",
  async submit(req, ctx) {
    return step(async () => {
      const out = await callJson<{ async?: string; error?: number; message?: string; request_id?: string }>(ctx, "FPT.AI", "https://api.fpt.ai/hmi/tts/v5", {
        method: "POST",
        headers: {
          "Content-Type": "text/plain; charset=utf-8",
          "api-key": ctx.credentials.apiKey ?? "",
          voice: req.voice && FPT_VOICES.includes(req.voice) ? req.voice : "banmai",
          speed: "",
          format: "mp3",
        },
        body: req.prompt,
      });
      if (out.error !== 0) throw new ProviderError(200, `FPT.AI refused (${out.error ?? "?"}): ${(out.message ?? "").slice(0, 120)}`, false);
      const handle = onHost(out.async, "fpt.ai");
      if (!handle) return { state: "failed", error: "FPT.AI gave no audio URL", retryable: false };
      return { state: "pending", handle, progress: 0 };
    });
  },
  async poll(handle, req, ctx) {
    return step(async () => {
      const url = onHost(handle, "fpt.ai");
      if (!url) return { state: "failed", error: "FPT.AI gave an audio URL off fpt.ai", retryable: false };
      const res = await ctx.http(url, { redirect: "error" });
      if (res.status === 404 || res.status === 403) return { state: "pending", handle, progress: null };
      if (!res.ok) return { state: "failed", error: `FPT.AI answered ${res.status}`, retryable: res.status >= 500 };
      const bytes = new Uint8Array(await res.arrayBuffer());
      return {
        state: "done",
        outputs: [{ kind: "bytes", bytes, contentType: (res.headers.get("content-type") ?? "audio/mpeg").split(";")[0]! }],
        usage: usage(kchars(req.prompt), priceOf("fptai", req.model)),
      };
    });
  },
};

// Viettel AI: POST /tts/speech_synthesis with the token in the body answers the audio; `tts_return_option` 3 asks
// for MP3.
const VIETTEL_VOICES = ["hn-quynhanh", "hn-thanhtung", "hcm-diemmy", "hcm-minhquan", "hue-maingoc", "hue-baoquoc"];

export const viettelTts: Adapter = {
  id: "viettel-tts",
  async submit(req, ctx) {
    return step(async () => {
      const audio = await callBytes(ctx, "Viettel AI", "https://viettelai.vn/tts/speech_synthesis", {
        method: "POST",
        headers: { "Content-Type": "application/json", accept: "*/*" },
        body: JSON.stringify({
          text: req.prompt,
          voice: req.voice && VIETTEL_VOICES.includes(req.voice) ? req.voice : "hn-quynhanh",
          speed: 1,
          tts_return_option: 3,
          token: ctx.credentials.token ?? "",
          without_filter: false,
        }),
      });
      return { state: "done", outputs: [{ kind: "bytes", ...audio }], usage: usage(kchars(req.prompt), priceOf("viettel", req.model)) };
    });
  },
};
