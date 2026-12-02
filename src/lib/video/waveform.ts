import type { Media } from "./timeline";

// The voice track's waveform, drawn from the audio itself: the browser fetches a line's audio (its https address, or
// its asset's link from the bucket), decodes it with the Web Audio API and keeps the loudest sample of each bar. A line
// with no audio yet (a sandbox stand-in, a job still running, a failed one) draws no bars: nothing is made up.

/** The decoded audio as the Web Audio API gives it. */
export interface DecodedAudio {
  numberOfChannels: number;
  length: number;
  getChannelData(channel: number): Float32Array;
}

/** The loudest sample of each of `bars` equal stretches, over every channel, scaled so the loudest bar is 1. Silence
 * gives bars of 0. */
export function peaks(channels: ArrayLike<number>[], bars: number): number[] {
  const n = Math.max(1, Math.floor(bars));
  const length = Math.max(0, ...channels.map((c) => c.length));
  const out = new Array<number>(n).fill(0);
  if (!length) return out;
  for (let b = 0; b < n; b++) {
    const from = Math.floor((b * length) / n);
    const to = Math.max(from + 1, Math.floor(((b + 1) * length) / n));
    let max = 0;
    for (const c of channels) {
      for (let i = from; i < to && i < c.length; i++) {
        const v = Math.abs(c[i]!);
        if (v > max) max = v;
      }
    }
    out[b] = max;
  }
  const top = Math.max(...out);
  return top > 0 ? out.map((v) => v / top) : out;
}

/** Bar heights in percent of the track: a floor so a quiet bar still shows, 100 for the loudest. */
export const barHeights = (p: number[], floor = 6) => p.map((v) => Math.round(floor + v * (100 - floor)));

/** Where a line's audio can be fetched from, or null when it has none yet. `assetUrl` resolves an asset's link. */
export async function audioUrlOf(media: Media, assetUrl: (assetId: string) => Promise<string | null>): Promise<string | null> {
  if (media.kind === "url") return media.url;
  if (media.kind === "asset") return assetUrl(media.assetId);
  return null;
}

/** Fetch and decode a line's audio and give its peaks; null when it has no audio or it cannot be read. */
export async function decodePeaks(
  url: string,
  bars: number,
  deps: { fetch: typeof fetch; decode: (bytes: ArrayBuffer) => Promise<DecodedAudio> },
): Promise<number[] | null> {
  try {
    const res = await deps.fetch(url);
    if (!res.ok) return null;
    const audio = await deps.decode(await res.arrayBuffer());
    const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i));
    return peaks(channels, bars);
  } catch {
    return null;
  }
}

/** The browser's decoder: an offline context decodes without a user gesture and plays nothing. */
export function browserDecode(bytes: ArrayBuffer): Promise<DecodedAudio> {
  const Ctx = (globalThis as { OfflineAudioContext?: typeof OfflineAudioContext }).OfflineAudioContext;
  if (!Ctx) return Promise.reject(new Error("no Web Audio in this browser"));
  return new Ctx(1, 1, 44_100).decodeAudioData(bytes);
}
