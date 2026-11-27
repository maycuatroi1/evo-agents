import { callBytes, callJson, charUsage, fromBase64, onHost, priceOf, step } from "./http";
import { ProviderError, type Adapter } from "./types";

// The voice adapters: Gemini TTS, ElevenLabs text to speech, FPT.AI TTS v5 and Viettel AI TTS. The price is per 1,000
// characters and the cost follows the characters really sent.

const chars = (text: string) => Array.from(text).length;

// Gemini TTS: generateContent with the AUDIO modality answers raw 16-bit PCM (24 kHz mono) in base64, which is wrapped
// in a WAV header so every player and ffmpeg read it. The voice is one of the model's prebuilt voices, chosen by name
// (any case); the model reads Vietnamese text in the Vietnamese it is written in. The default voice is Kore.
const GEMINI = "https://generativelanguage.googleapis.com/v1beta/models";
export const GEMINI_VOICES = ["Kore", "Puck", "Charon", "Zephyr", "Aoede", "Leda", "Fenrir", "Orus", "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat"] as const;
export const GEMINI_DEFAULT_VOICE = "Kore";

/** The prebuilt voice a name asks for, ignoring case; the default for a name the model does not have. */
export function geminiVoice(name: string | undefined): string {
  return GEMINI_VOICES.find((v) => v.toLowerCase() === name?.trim().toLowerCase()) ?? GEMINI_DEFAULT_VOICE;
}

/** 16-bit mono PCM as a WAV file. */
export function wavOf(pcm: Uint8Array, sampleRate: number): Uint8Array {
  const head = Buffer.alloc(44);
  head.write("RIFF", 0);
  head.writeUInt32LE(36 + pcm.length, 4);
  head.write("WAVEfmt ", 8);
  head.writeUInt32LE(16, 16);
  head.writeUInt16LE(1, 20);
  head.writeUInt16LE(1, 22);
  head.writeUInt32LE(sampleRate, 24);
  head.writeUInt32LE(sampleRate * 2, 28);
  head.writeUInt16LE(2, 32);
  head.writeUInt16LE(16, 34);
  head.write("data", 36);
  head.writeUInt32LE(pcm.length, 40);
  return new Uint8Array(Buffer.concat([head, pcm]));
}

export const geminiTts: Adapter = {
  id: "gemini-tts",
  async submit(req, ctx) {
    return step(async () => {
      const out = await callJson<{ candidates?: { content?: { parts?: { inlineData?: { data?: string; mimeType?: string } }[] }; finishReason?: string }[] }>(
        ctx,
        "Gemini TTS",
        `${GEMINI}/${encodeURIComponent(req.model)}:generateContent`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json", "x-goog-api-key": ctx.credentials.apiKey ?? "" },
          body: JSON.stringify({
            contents: [{ role: "user", parts: [{ text: req.prompt }] }],
            generationConfig: {
              responseModalities: ["AUDIO"],
              speechConfig: { voiceConfig: { prebuiltVoiceConfig: { voiceName: geminiVoice(req.voice) } } },
            },
          }),
        },
      );
      const part = out.candidates?.[0]?.content?.parts?.find((p) => p.inlineData?.data)?.inlineData;
      if (!part?.data) return { state: "failed", error: `Gemini TTS returned no audio (${out.candidates?.[0]?.finishReason ?? "no candidate"})`, retryable: false };
      const mime = part.mimeType ?? "";
      const rate = Number(/rate=(\d+)/.exec(mime)?.[1] ?? 24000);
      const raw = fromBase64(part.data);
      // The model's own answer is PCM; a container type it already speaks is passed on as it is.
      const pcm = !mime || mime.startsWith("audio/L16") || mime.includes("pcm");
      const output = pcm ? { bytes: wavOf(raw, rate), contentType: "audio/wav" } : { bytes: raw, contentType: mime.split(";")[0]! };
      return { state: "done", outputs: [{ kind: "bytes", ...output }], usage: charUsage(chars(req.prompt), priceOf("geminitts", req.model)) };
    });
  },
};

// ElevenLabs: POST /v1/text-to-speech/{voice_id} answers the audio itself.
const ELEVEN_DEFAULT_VOICE = "21m00Tcm4TlvDq8ikWAM";

export const elevenlabs: Adapter = {
  id: "elevenlabs",
  async submit(req, ctx) {
    return step(async () => {
      const voice = req.voice && /^[A-Za-z0-9]{20}$/.test(req.voice) ? req.voice : ELEVEN_DEFAULT_VOICE;
      const audio = await callBytes(ctx, "ElevenLabs", `https://api.elevenlabs.io/v1/text-to-speech/${voice}?output_format=mp3_44100_128`, {
        method: "POST",
        headers: { "Content-Type": "application/json", accept: "audio/mpeg", "xi-api-key": ctx.credentials.apiKey ?? "" },
        body: JSON.stringify({ text: req.prompt, model_id: req.model }),
      });
      return { state: "done", outputs: [{ kind: "bytes", ...audio }], usage: charUsage(chars(req.prompt), priceOf("elevenlabs", req.model)) };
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
        usage: charUsage(chars(req.prompt), priceOf("fptai", req.model)),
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
      return { state: "done", outputs: [{ kind: "bytes", ...audio }], usage: charUsage(chars(req.prompt), priceOf("viettel", req.model)) };
    });
  },
};
