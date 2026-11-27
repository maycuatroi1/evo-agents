import { callJson, fromBase64, priceOf, step } from "./http";
import type { Adapter } from "./types";

// The music adapter: Google Lyria through the Gemini API (lyria-3.5, lyria-3-clip-preview). A call is one prompt that
// describes the music; the answer holds the clip as inline audio. Priced per clip.

const GEMINI = "https://generativelanguage.googleapis.com/v1beta/models";

export const lyria: Adapter = {
  id: "lyria",
  async submit(req, ctx) {
    return step(async () => {
      const out = await callJson<{ candidates?: { content?: { parts?: { inlineData?: { data?: string; mimeType?: string } }[] }; finishReason?: string }[] }>(
        ctx,
        "Lyria",
        `${GEMINI}/${encodeURIComponent(req.model)}:generateContent`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json", "x-goog-api-key": ctx.credentials.apiKey ?? "" },
          body: JSON.stringify({ contents: [{ role: "user", parts: [{ text: req.prompt }] }], generationConfig: { responseModalities: ["AUDIO", "TEXT"] } }),
        },
      );
      const clips = (out.candidates?.[0]?.content?.parts ?? []).filter((p) => p.inlineData?.data);
      if (!clips.length) return { state: "failed", error: `Lyria returned no audio (${out.candidates?.[0]?.finishReason ?? "no candidate"})`, retryable: false };
      const first = clips[0]!.inlineData!;
      return {
        state: "done",
        outputs: [{ kind: "bytes", bytes: fromBase64(first.data!), contentType: (first.mimeType ?? "audio/mpeg").split(";")[0]! }],
        usage: { units: 1, costUsd: priceOf("lyria", req.model) },
      };
    });
  },
};
