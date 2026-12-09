import { z } from "zod";
import { duckExpression } from "../render/engine";

export { duckExpression };

// The cut of a campaign's video as a timeline of tracks: the shots end to end on the video track, one caption per
// shot on the caption track, the voice-over lines the voice connector read, and a music bed that is lowered under the
// voice. Times are whole milliseconds, so the layout the browser previews and the one the render service cuts agree
// to the frame. Browser-safe: the preview, the server routes and the render spec all read the same functions.

export const ASPECTS = ["9:16", "1:1", "16:9"] as const;
export type Aspect = (typeof ASPECTS)[number];

/** The pixel size the render service cuts each aspect to. */
export const FRAME_SIZE: Record<Aspect, { width: number; height: number }> = {
  "9:16": { width: 1080, height: 1920 },
  "1:1": { width: 1080, height: 1080 },
  "16:9": { width: 1920, height: 1080 },
};

export const MIN_SHOT_MS = 500;
export const MAX_SHOT_MS = 20_000;
export const MAX_SHOTS = 40;
export const MAX_TOTAL_MS = 180_000;
/** How far a single request may extend a shot. */
export const MAX_EXTEND_MS = 10_000;
export const DEFAULT_SHOT_MS = 3000;
/** The music bed under the voice-over: lowered by 8 dB, with a 250 ms ramp on either side of each line. */
export const DEFAULT_DUCK_DB = -8;
export const DEFAULT_RAMP_MS = 250;

const Https = z.string().url().max(4000).refine((u) => u.startsWith("https://"), "https only");

/** Where a clip's media is: a deterministic stand-in of a sandbox connector, an asset in the bucket, the https
 * address a live connector answered with, a provider's long job still running (filled in with its asset when the job
 * settles), or a job that failed with nothing in its place. The app never holds the bytes of any of them. */
export const Media = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("sandbox"), ref: z.string().min(1).max(300) }),
  z.object({ kind: z.literal("asset"), assetId: z.string().uuid() }),
  z.object({ kind: z.literal("url"), url: Https }),
  z.object({ kind: z.literal("job"), jobId: z.string().uuid() }),
  z.object({ kind: z.literal("failed"), error: z.string().max(300) }),
]);
export type Media = z.infer<typeof Media>;

const Finding = z.object({ kind: z.string().max(40), count: z.number().int().min(0) });

/** The usage rights a library clip or track carried when it was placed, as the shot panel shows them. */
export const PlacedRights = z.object({
  licence: z.string().max(200).nullable(),
  expiresAt: z.string().max(40).nullable(),
  channels: z.array(z.string().max(40)).max(20),
  regions: z.array(z.string().max(40)).max(20),
});
export type PlacedRights = z.infer<typeof PlacedRights>;

export const ShotVersion = z.object({
  n: z.number().int().min(1),
  /** generate: a new shot; extend: the same shot made longer; replace: made again with a change asked for. */
  op: z.enum(["generate", "extend", "replace", "asset"]),
  /** The crew agent that made it, and the connector it went through. */
  agent: z.enum(["visual", "producer"]),
  connector: z.string().min(1).max(40),
  mode: z.enum(["sandbox", "live"]),
  /** The prompt as it left, after the DLP policy masked it: what the shot panel shows. */
  prompt: z.string().max(8000),
  media: Media,
  /** The length of the clip the connector made. */
  durationMs: z.number().int().min(MIN_SHOT_MS).max(MAX_SHOT_MS),
  findings: z.array(Finding).max(20).default([]),
  note: z.string().max(2000).optional(),
  rights: PlacedRights.optional(),
  at: z.string().max(40),
});
export type ShotVersion = z.infer<typeof ShotVersion>;

export const Shot = z.object({
  id: z.string().min(1).max(60),
  title: z.string().max(120),
  caption: z.string().max(500),
  /** What the shot shows, as the storyboard or the person put it; the generation prompts start from it. */
  brief: z.string().max(2000),
  durationMs: z.number().int().min(MIN_SHOT_MS).max(MAX_SHOT_MS),
  /** The version on the timeline; the others stay listed. */
  current: z.number().int().min(1),
  versions: z.array(ShotVersion).min(1).max(50),
  /** The background of a sandbox stand-in, in the preview and in the render. */
  tone: z.string().regex(/^#[0-9a-fA-F]{6}$/),
});
export type Shot = z.infer<typeof Shot>;

export const VoiceLine = z.object({
  id: z.string().min(1).max(60),
  shotId: z.string().min(1).max(60),
  text: z.string().max(500),
  /** From the start of its shot. */
  offsetMs: z.number().int().min(0).max(MAX_SHOT_MS),
  durationMs: z.number().int().min(100).max(MAX_SHOT_MS),
  connector: z.string().min(1).max(40),
  voice: z.string().max(60),
  mode: z.enum(["sandbox", "live"]),
  prompt: z.string().max(4000),
  media: Media,
  at: z.string().max(40),
});
export type VoiceLine = z.infer<typeof VoiceLine>;

export const Music = z.object({
  media: Media.nullable(),
  name: z.string().max(200),
  gainDb: z.number().min(-30).max(6),
  duckDb: z.number().min(-30).max(0),
  rampMs: z.number().int().min(0).max(2000),
  rights: PlacedRights.optional(),
});
export type Music = z.infer<typeof Music>;

export const Timeline = z.object({
  shots: z.array(Shot).max(MAX_SHOTS),
  voice: z.array(VoiceLine).max(MAX_SHOTS * 4),
  music: Music,
});
export type Timeline = z.infer<typeof Timeline>;

export function emptyTimeline(): Timeline {
  return {
    shots: [],
    voice: [],
    music: { media: { kind: "sandbox", ref: "music/bed" }, name: "Sandbox bed", gainDb: -6, duckDb: DEFAULT_DUCK_DB, rampMs: DEFAULT_RAMP_MS },
  };
}

/** A timeline read back from storage; anything that does not parse starts empty instead of breaking the screen. */
export function readTimeline(raw: unknown): Timeline {
  const parsed = Timeline.safeParse(raw);
  return parsed.success ? parsed.data : emptyTimeline();
}

// ---- layout -------------------------------------------------------------------------------------------------------

export interface PlacedShot extends Shot {
  index: number;
  startMs: number;
  endMs: number;
}

export function totalMs(t: Timeline): number {
  return t.shots.reduce((sum, s) => sum + s.durationMs, 0);
}

/** The shots with where each starts and ends, end to end from zero. */
export function layout(t: Timeline): PlacedShot[] {
  let at = 0;
  return t.shots.map((s, index) => {
    const placed = { ...s, index, startMs: at, endMs: at + s.durationMs };
    at += s.durationMs;
    return placed;
  });
}

/** The index of the shot playing at `ms`; the last shot at the very end; -1 on an empty timeline. */
export function shotIndexAt(t: Timeline, ms: number): number {
  if (!t.shots.length) return -1;
  const placed = layout(t);
  const hit = placed.findIndex((s) => ms >= s.startMs && ms < s.endMs);
  if (hit >= 0) return hit;
  return ms < 0 ? 0 : placed.length - 1;
}

/** Where the playhead goes on "back one shot" and "forward one shot": the start of the shot before or after. */
export function stepShot(t: Timeline, ms: number, dir: -1 | 1): number {
  const placed = layout(t);
  if (!placed.length) return 0;
  const i = shotIndexAt(t, ms);
  const next = Math.min(placed.length - 1, Math.max(0, i + dir));
  return placed[next]!.startMs;
}

/** The playhead kept on the timeline: from zero to the last millisecond before the end. */
export function clampPlayhead(t: Timeline, ms: number): number {
  const end = totalMs(t);
  if (!Number.isFinite(ms) || ms <= 0 || end === 0) return 0;
  return Math.min(Math.round(ms), end - 1);
}

export function currentVersion(s: Shot): ShotVersion {
  return s.versions.find((v) => v.n === s.current) ?? s.versions[s.versions.length - 1]!;
}

export interface Caption {
  shotId: string;
  startMs: number;
  endMs: number;
  text: string;
}

/** One caption per shot with text, over the whole shot. */
export function captions(t: Timeline): Caption[] {
  return layout(t)
    .filter((s) => s.caption.trim())
    .map((s) => ({ shotId: s.id, startMs: s.startMs, endMs: s.endMs, text: s.caption.trim() }));
}

export interface Segment {
  startMs: number;
  endMs: number;
}

export interface PlacedVoice extends VoiceLine, Segment {}

/** The voice-over lines at their place on the timeline, each cut at the end of its shot; lines of a shot that is
 * gone are left out. */
export function placedVoice(t: Timeline): PlacedVoice[] {
  const byId = new Map(layout(t).map((s) => [s.id, s]));
  const out: PlacedVoice[] = [];
  for (const v of t.voice) {
    const s = byId.get(v.shotId);
    if (!s) continue;
    const startMs = Math.min(s.endMs, s.startMs + v.offsetMs);
    const endMs = Math.min(s.endMs, startMs + v.durationMs);
    if (endMs > startMs) out.push({ ...v, startMs, endMs });
  }
  return out.sort((a, b) => a.startMs - b.startMs);
}

/** The stretches where someone speaks, overlapping lines merged. */
export function speechSegments(t: Timeline): Segment[] {
  const out: Segment[] = [];
  for (const v of placedVoice(t)) {
    const last = out[out.length - 1];
    if (last && v.startMs <= last.endMs) last.endMs = Math.max(last.endMs, v.endMs);
    else out.push({ startMs: v.startMs, endMs: v.endMs });
  }
  return out;
}

export const dbToGain = (db: number) => 10 ** (db / 20);

/** How far the music is lowered at `ms`, from 0 (not at all) to 1 (fully, by duckDb): it ramps down over `rampMs`
 * before a line starts and back up over `rampMs` after it ends. The render service writes the same curve as an
 * ffmpeg volume expression (duckExpression), so the preview and the MP4 duck alike. */
export function duckAmount(ms: number, segments: Segment[], rampMs: number): number {
  let amount = 0;
  for (const s of segments) {
    if (ms >= s.startMs && ms <= s.endMs) return 1;
    if (rampMs <= 0) continue;
    const before = (ms - (s.startMs - rampMs)) / rampMs;
    const after = (s.endMs + rampMs - ms) / rampMs;
    const a = Math.min(clamp01(before), clamp01(after));
    if (a > amount) amount = a;
  }
  return amount;
}

/** The music's level in dB at `ms`: its own gain, lowered under the voice. */
export function musicDbAt(t: Timeline, ms: number, segments = speechSegments(t)): number {
  return t.music.gainDb + t.music.duckDb * duckAmount(ms, segments, t.music.rampMs);
}

/** The music's level sampled at `points` evenly spaced times, for the envelope drawn on the music track. */
export function musicEnvelope(t: Timeline, points: number): { ms: number; db: number }[] {
  const end = totalMs(t);
  if (!end || points < 2) return [];
  const segments = speechSegments(t);
  return Array.from({ length: points }, (_, i) => {
    const ms = Math.round((end * i) / (points - 1));
    return { ms, db: musicDbAt(t, ms, segments) };
  });
}

const clamp01 = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x);

/** mm:ss.t of a time in milliseconds. */
export function timecode(ms: number): string {
  const tenths = Math.floor(Math.max(0, ms) / 100);
  const s = Math.floor(tenths / 10);
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}.${tenths % 10}`;
}

/** About how long a voice reads `text`: 2.6 words a second, never under 0.8 s. */
export function speechMs(text: string): number {
  const words = text.trim().split(/\s+/).filter(Boolean).length;
  return Math.max(800, Math.round((words / 2.6) * 1000));
}

// ---- edits --------------------------------------------------------------------------------------------------------

export class TimelineError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

function findShot(t: Timeline, shotId: string): Shot {
  const s = t.shots.find((x) => x.id === shotId);
  if (!s) throw new TimelineError(404, `no shot ${shotId} on this cut`);
  return s;
}

function checkTotal(t: Timeline) {
  if (totalMs(t) > MAX_TOTAL_MS) throw new TimelineError(422, `a cut runs at most ${MAX_TOTAL_MS / 1000} s`);
}

const TONES = ["#1E2A44", "#0E3B6E", "#174A5C", "#3A2F4F", "#0B1F3A", "#2D3B2A", "#4A2C2A", "#263445"];

/** A new shot at the end, or at `at`, with its first version. */
export function addShot(t: Timeline, input: { id: string; title: string; caption: string; brief: string; version: ShotVersion; at?: number }): Timeline {
  if (t.shots.length >= MAX_SHOTS) throw new TimelineError(422, `a cut holds at most ${MAX_SHOTS} shots`);
  const shot: Shot = {
    id: input.id,
    title: input.title,
    caption: input.caption,
    brief: input.brief,
    durationMs: input.version.durationMs,
    current: input.version.n,
    versions: [input.version],
    tone: TONES[t.shots.length % TONES.length]!,
  };
  const shots = [...t.shots];
  shots.splice(input.at === undefined ? shots.length : Math.max(0, Math.min(shots.length, input.at)), 0, shot);
  const next = { ...t, shots };
  checkTotal(next);
  return next;
}

/** A new version of a shot, made current; the shot takes the new version's length. */
export function pushVersion(t: Timeline, shotId: string, version: Omit<ShotVersion, "n">): { timeline: Timeline; version: ShotVersion } {
  const s = findShot(t, shotId);
  if (s.versions.length >= 50) throw new TimelineError(422, "a shot keeps at most 50 versions");
  const v: ShotVersion = { ...version, n: Math.max(...s.versions.map((x) => x.n)) + 1 };
  const next = mapShot(t, shotId, (x) => ({ ...x, versions: [...x.versions, v], current: v.n, durationMs: v.durationMs }));
  checkTotal(next);
  return { timeline: next, version: v };
}

/** Put an earlier (or later) version of a shot back on the timeline. Nothing is deleted. */
export function pickVersion(t: Timeline, shotId: string, n: number): Timeline {
  const s = findShot(t, shotId);
  const v = s.versions.find((x) => x.n === n);
  if (!v) throw new TimelineError(404, `shot ${shotId} has no version ${n}`);
  const next = mapShot(t, shotId, (x) => ({ ...x, current: n, durationMs: v.durationMs }));
  checkTotal(next);
  return next;
}

export function editShot(t: Timeline, shotId: string, patch: { title?: string; caption?: string }): Timeline {
  findShot(t, shotId);
  return mapShot(t, shotId, (x) => ({ ...x, ...(patch.title !== undefined ? { title: patch.title } : {}), ...(patch.caption !== undefined ? { caption: patch.caption } : {}) }));
}

/** A shot taken off the cut, with its voice-over lines. */
export function removeShot(t: Timeline, shotId: string): Timeline {
  findShot(t, shotId);
  return { ...t, shots: t.shots.filter((s) => s.id !== shotId), voice: t.voice.filter((v) => v.shotId !== shotId) };
}

/** A shot moved to position `to` (0-based). */
export function moveShot(t: Timeline, shotId: string, to: number): Timeline {
  const from = t.shots.findIndex((s) => s.id === shotId);
  if (from < 0) throw new TimelineError(404, `no shot ${shotId} on this cut`);
  const shots = [...t.shots];
  const [s] = shots.splice(from, 1);
  shots.splice(Math.max(0, Math.min(shots.length, to)), 0, s!);
  return { ...t, shots };
}

/** The voice-over of the given shots replaced by `lines`; the other shots keep theirs. */
export function setVoice(t: Timeline, shotIds: string[], lines: VoiceLine[]): Timeline {
  const ids = new Set(shotIds);
  return { ...t, voice: [...t.voice.filter((v) => !ids.has(v.shotId)), ...lines] };
}

export function setMusic(t: Timeline, music: Partial<Music>): Timeline {
  return { ...t, music: Music.parse({ ...t.music, ...music }) };
}

function mapShot(t: Timeline, shotId: string, fn: (s: Shot) => Shot): Timeline {
  return { ...t, shots: t.shots.map((s) => (s.id === shotId ? fn(s) : s)) };
}

// ---- long jobs ----------------------------------------------------------------------------------------------------

/** What a settled job puts in place of its media: the asset or stand-in it made, and the connector and mode that made
 * it when a fallback took over. */
export interface Settled {
  media: Media;
  connector?: string;
  mode?: "sandbox" | "live";
}

/** The provider jobs the cut still waits on, in its shots' versions and its voice-over. */
export function pendingJobs(t: Timeline): string[] {
  const ids = new Set<string>();
  for (const s of t.shots) for (const v of s.versions) if (v.media.kind === "job") ids.add(v.media.jobId);
  for (const v of t.voice) if (v.media.kind === "job") ids.add(v.media.jobId);
  return [...ids];
}

/** The cut with each settled job's media filled in; the same timeline when none of its jobs settled. */
export function fillJobs(t: Timeline, settled: ReadonlyMap<string, Settled>): Timeline {
  let changed = false;
  const fill = <V extends { media: Media; connector: string; mode: "sandbox" | "live" }>(v: V): V => {
    const done = v.media.kind === "job" ? settled.get(v.media.jobId) : undefined;
    if (!done) return v;
    changed = true;
    return { ...v, media: done.media, connector: done.connector ?? v.connector, mode: done.mode ?? v.mode };
  };
  const shots = t.shots.map((s) => ({ ...s, versions: s.versions.map(fill) }));
  const voice = t.voice.map(fill);
  return changed ? { ...t, shots, voice } : t;
}

// ---- pins ---------------------------------------------------------------------------------------------------------

export const PinBody = z.object({
  timeMs: z.number().int().min(0).max(MAX_TOTAL_MS),
  body: z.string().trim().min(1).max(2000),
});

/** A pin's place on the timeline, from 0 to 100 percent; past the end it sits at the end. */
export function pinPercent(t: Timeline, timeMs: number): number {
  const end = totalMs(t);
  return end ? Math.min(100, (timeMs / end) * 100) : 0;
}
