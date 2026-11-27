import type { AdapterId } from "../registry";
import { fal, replicate } from "./aggregators";
import { firefly, flux, geminiImage, imagen, openaiImage } from "./image";
import type { Adapter } from "./types";
import { kling, luma, runway, veo } from "./video";
import { lyria } from "./music";
import { elevenlabs, fptTts, geminiTts, viettelTts } from "./voice";

export * from "./types";

/** One adapter per provider API. Server only: the adapters see the key. */
export const ADAPTERS: Record<AdapterId, Adapter> = {
  firefly,
  "openai-image": openaiImage,
  imagen,
  "gemini-image": geminiImage,
  flux,
  veo,
  runway,
  kling,
  luma,
  elevenlabs,
  "gemini-tts": geminiTts,
  lyria,
  "fpt-tts": fptTts,
  "viettel-tts": viettelTts,
  fal,
  replicate,
};

export function adapterOf(id: AdapterId): Adapter {
  return ADAPTERS[id];
}
