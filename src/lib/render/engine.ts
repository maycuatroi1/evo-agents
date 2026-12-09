// The render service's engine: what a render job is, the ffmpeg command line that cuts it, and the queue that runs a
// bounded number of them at once. No imports on purpose: the render image runs this file as it is (Node strips the
// types), next to a static ffmpeg, with no node_modules; the app reads the same types and builds the same spec.
// Media never passes through the app: the spec carries presigned addresses, ffmpeg reads the clips straight from
// the bucket and the service puts the MP4 back on a presigned PUT.

export const RENDER_SIZES = [
  { width: 1080, height: 1920 },
  { width: 1080, height: 1080 },
  { width: 1920, height: 1080 },
] as const;

export const RENDER_FPS = 30;
export const RENDER_MAX_SHOTS = 40;
export const RENDER_MAX_MS = 180_000;
export const RENDER_MAX_VOICE = 160;

export type Source = { url: string } | { color: string };

export interface RenderShot {
  durationMs: number;
  source: Source;
  caption: string;
  /** The source is a still image: it moves (a slow zoom or a pan, by turns) and fades in and out, instead of
   * standing frozen. A clip is cut as it is. */
  still?: boolean;
}

/** The longest fade of a still at either end of its shot, in ms. */
export const STILL_FADE_MS = 300;
/** How far a still's zoom or pan travels over its shot: 12% of the frame. */
export const STILL_TRAVEL = 0.12;

export interface RenderVoice {
  url: string;
  startMs: number;
  durationMs: number;
}

export interface RenderMusic {
  url: string;
  gainDb: number;
  duckDb: number;
  rampMs: number;
}

/** The closing card: the brand lock's master logo laid as it is, scaled whole, centred on a plain background. */
export interface RenderEndCard {
  logoUrl: string;
  durationMs: number;
  color: string;
}

export const END_CARD_MIN_MS = 1000;
export const END_CARD_MAX_MS = 5000;
/** The logo's box on the end card: 40% of the frame's shorter side. */
export const END_CARD_LOGO_SHARE = 0.4;

export interface RenderSpec {
  id: string;
  width: number;
  height: number;
  shots: RenderShot[];
  voice: RenderVoice[];
  music: RenderMusic | null;
  endCard?: RenderEndCard | null;
  /** The presigned PUT the MP4 goes to. */
  output: { url: string };
}

export interface Segment {
  startMs: number;
  endMs: number;
}

export class SpecError extends Error {}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const int = (v: unknown, min: number, max: number, what: string): number => {
  if (typeof v !== "number" || !Number.isInteger(v) || v < min || v > max) throw new SpecError(`${what} must be a whole number from ${min} to ${max}`);
  return v;
};
const num = (v: unknown, min: number, max: number, what: string): number => {
  if (typeof v !== "number" || !Number.isFinite(v) || v < min || v > max) throw new SpecError(`${what} must be a number from ${min} to ${max}`);
  return v;
};

/** An http(s) address whose host the service may reach; `allowHost` says which (the bucket's, in a deployment). */
function address(v: unknown, what: string, allowHost: (host: string) => boolean): string {
  if (typeof v !== "string" || v.length > 8000) throw new SpecError(`${what} must be an address`);
  let u: URL;
  try {
    u = new URL(v);
  } catch {
    throw new SpecError(`${what} must be an address`);
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") throw new SpecError(`${what} must be http or https`);
  if (u.username || u.password) throw new SpecError(`${what} must not carry credentials`);
  if (!allowHost(u.host)) throw new SpecError(`${what} points at a host the render service does not read`);
  return u.toString();
}

/** A render spec read from a request, or a SpecError saying what is wrong. Nothing of it reaches ffmpeg unchecked:
 * numbers are bounded, colours are hex, addresses are http(s) on allowed hosts, captions are plain text. */
export function validateSpec(raw: unknown, allowHost: (host: string) => boolean = () => true): RenderSpec {
  if (!isObj(raw)) throw new SpecError("a render spec is an object");
  const id = raw.id;
  if (typeof id !== "string" || !/^[A-Za-z0-9-]{1,80}$/.test(id)) throw new SpecError("id must be 1 to 80 letters, digits or dashes");
  const width = int(raw.width, 16, 4096, "width");
  const height = int(raw.height, 16, 4096, "height");
  if (!RENDER_SIZES.some((s) => s.width === width && s.height === height)) throw new SpecError("the size is not one of 9:16, 1:1 or 16:9");
  if (!Array.isArray(raw.shots) || raw.shots.length < 1 || raw.shots.length > RENDER_MAX_SHOTS) throw new SpecError(`a cut has 1 to ${RENDER_MAX_SHOTS} shots`);
  const shots: RenderShot[] = raw.shots.map((s: unknown, i: number) => {
    if (!isObj(s)) throw new SpecError(`shot ${i + 1} is an object`);
    const durationMs = int(s.durationMs, 100, 60_000, `shot ${i + 1} duration`);
    const src = s.source;
    if (!isObj(src)) throw new SpecError(`shot ${i + 1} needs a source`);
    let source: Source;
    if ("url" in src) source = { url: address(src.url, `shot ${i + 1} source`, allowHost) };
    else if (typeof src.color === "string" && /^#[0-9a-fA-F]{6}$/.test(src.color)) source = { color: src.color };
    else throw new SpecError(`shot ${i + 1} source is an address or a #rrggbb colour`);
    const caption = typeof s.caption === "string" ? s.caption : "";
    if (caption.length > 500) throw new SpecError(`shot ${i + 1} caption runs over 500 characters`);
    const shot: RenderShot = { durationMs, source, caption };
    if (s.still !== undefined && s.still !== null) {
      if (typeof s.still !== "boolean") throw new SpecError(`shot ${i + 1} still is true or false`);
      if (s.still && "url" in source) shot.still = true;
    }
    return shot;
  });
  const total = shots.reduce((a, s) => a + s.durationMs, 0);
  if (total > RENDER_MAX_MS) throw new SpecError(`a cut runs at most ${RENDER_MAX_MS / 1000} s`);
  const rawVoice = raw.voice ?? [];
  if (!Array.isArray(rawVoice) || rawVoice.length > RENDER_MAX_VOICE) throw new SpecError(`at most ${RENDER_MAX_VOICE} voice lines`);
  const voice: RenderVoice[] = rawVoice.map((v: unknown, i: number) => {
    if (!isObj(v)) throw new SpecError(`voice line ${i + 1} is an object`);
    const startMs = int(v.startMs, 0, total, `voice line ${i + 1} start`);
    return { url: address(v.url, `voice line ${i + 1}`, allowHost), startMs, durationMs: int(v.durationMs, 100, total - startMs || 100, `voice line ${i + 1} duration`) };
  });
  let music: RenderMusic | null = null;
  if (raw.music !== null && raw.music !== undefined) {
    const m = raw.music;
    if (!isObj(m)) throw new SpecError("music is an object or null");
    music = {
      url: address(m.url, "music", allowHost),
      gainDb: num(m.gainDb, -30, 6, "music gain"),
      duckDb: num(m.duckDb, -30, 0, "music ducking"),
      rampMs: int(m.rampMs, 0, 2000, "music ramp"),
    };
  }
  let endCard: RenderEndCard | null = null;
  if (raw.endCard !== null && raw.endCard !== undefined) {
    const c = raw.endCard;
    if (!isObj(c)) throw new SpecError("endCard is an object or null");
    if (typeof c.color !== "string" || !/^#[0-9a-fA-F]{6}$/.test(c.color)) throw new SpecError("endCard colour is #rrggbb");
    endCard = {
      logoUrl: address(c.logoUrl, "endCard logo", allowHost),
      durationMs: int(c.durationMs, END_CARD_MIN_MS, END_CARD_MAX_MS, "endCard duration"),
      color: c.color,
    };
  }
  const out = raw.output;
  if (!isObj(out)) throw new SpecError("output needs an address");
  const spec: RenderSpec = { id, width, height, shots, voice, music, output: { url: address(out.url, "output", allowHost) } };
  if (endCard) spec.endCard = endCard;
  return spec;
}

export const specMs = (s: RenderSpec) => s.shots.reduce((a, x) => a + x.durationMs, 0) + (s.endCard?.durationMs ?? 0);

/** The stretches where the voice-over speaks, overlapping lines merged. */
export function speechOf(voice: RenderVoice[]): Segment[] {
  const out: Segment[] = [];
  for (const v of [...voice].sort((a, b) => a.startMs - b.startMs)) {
    const last = out[out.length - 1];
    const seg = { startMs: v.startMs, endMs: v.startMs + v.durationMs };
    if (last && seg.startMs <= last.endMs) last.endMs = Math.max(last.endMs, seg.endMs);
    else out.push(seg);
  }
  return out;
}

const fix = (x: number) => String(Math.round(x * 1000) / 1000);

/** The ducking curve as an ffmpeg expression of `t` in seconds, from 0 (music at its level) to 1 (lowered fully): it
 * ramps over `rampMs` into and out of each speech segment. The preview draws the same curve (duckAmount). */
export function duckExpression(segments: Segment[], rampMs: number): string {
  if (!segments.length) return "0";
  const r = Math.max(rampMs, 1) / 1000;
  const parts = segments.map((s) => {
    const a = s.startMs / 1000;
    const b = s.endMs / 1000;
    return `min(clip((t-${fix(a - r)})/${fix(r)},0,1),clip((${fix(b + r)}-t)/${fix(r)},0,1))`;
  });
  return parts.reduce((acc, p) => `max(${acc},${p})`);
}

/** A caption broken into lines that fit the frame: drawtext does not wrap. */
export function wrapCaption(text: string, maxChars: number): string {
  const lines: string[] = [];
  let cur = "";
  for (const word of text.replace(/\s+/g, " ").trim().split(" ")) {
    if (!word) continue;
    if (cur && (cur + " " + word).length > maxChars) {
      lines.push(cur);
      cur = word;
    } else cur = cur ? `${cur} ${word}` : word;
  }
  if (cur) lines.push(cur);
  return lines.slice(0, 4).join("\n");
}

/** A value inside an ffmpeg filter graph: quoted, with the quote and the backslash escaped. */
const quoted = (s: string) => `'${s.replace(/\\/g, "\\\\").replace(/'/g, "'\\''")}'`;

export interface FfmpegPlan {
  args: string[];
  /** Files to write before running: the caption texts drawtext reads (no caption text goes on the command line). */
  files: { path: string; content: string }[];
  output: string;
  durationMs: number;
}

/** The ffmpeg command that cuts `spec` into an H.264/AAC MP4 at `workdir`/out.mp4. A shot from an address is scaled
 * to cover the frame and cropped, held on its last frame if it runs short (a still image moves and fades, see
 * RenderShot.still); a shot with a colour is a stand-in of a
 * sandbox clip. Captions are burned in over their shot; the voice-over lines are mixed at their place and the music
 * bed is lowered under them on the same curve the preview draws. An end card closes the cut with the locked logo
 * overlaid by ffmpeg, scaled whole and never redrawn. */
export function ffmpegArgs(spec: RenderSpec, workdir: string, fontfile: string): FfmpegPlan {
  const W = spec.width;
  const H = spec.height;
  const totalMs = specMs(spec);
  const T = fix(totalMs / 1000);
  const net = ["-protocol_whitelist", "http,https,tcp,tls,crypto", "-rw_timeout", "30000000"];
  const args = ["-hide_banner", "-nostdin", "-y", "-loglevel", "error"];
  const graph: string[] = [];
  const files: FfmpegPlan["files"] = [];
  let input = 0;

  const labels = spec.shots.map((s, i) => {
    const D = fix(s.durationMs / 1000);
    const k = input++;
    if ("url" in s.source && s.still) {
      // A still: looped into frames, moved by zoompan on a 2x canvas (a smooth move at whole pixels), and faded
      // through black at both ends. Even shots zoom in slowly, odd shots pan across; the length is the shot's.
      const frames = Math.max(1, Math.round((s.durationMs / 1000) * RENDER_FPS));
      const f = fix(Math.min(STILL_FADE_MS, s.durationMs / 4) / 1000);
      const move =
        i % 2 === 0
          ? `z='1+${STILL_TRAVEL}*on/${frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'`
          : `z=${1 + STILL_TRAVEL}:x='(iw-iw/zoom)*on/${frames}':y='ih/2-(ih/zoom/2)'`;
      args.push(...net, "-loop", "1", "-framerate", String(RENDER_FPS), "-t", D, "-i", s.source.url);
      graph.push(
        `[${k}:v]scale=${W * 2}:${H * 2}:force_original_aspect_ratio=increase,crop=${W * 2}:${H * 2},setsar=1,` +
          `zoompan=${move}:d=1:s=${W}x${H}:fps=${RENDER_FPS},format=yuv420p,trim=duration=${D},setpts=PTS-STARTPTS,` +
          `fade=t=in:st=0:d=${f},fade=t=out:st=${fix(s.durationMs / 1000 - Number(f))}:d=${f}[v${i}]`,
      );
    } else if ("url" in s.source) {
      args.push(...net, "-t", D, "-i", s.source.url);
      graph.push(
        `[${k}:v]scale=${W}:${H}:force_original_aspect_ratio=increase,crop=${W}:${H},setsar=1,fps=${RENDER_FPS},format=yuv420p,` +
          `tpad=stop_mode=clone:stop_duration=${D},trim=duration=${D},setpts=PTS-STARTPTS[v${i}]`,
      );
    } else {
      args.push("-f", "lavfi", "-t", D, "-i", `color=c=0x${s.source.color.slice(1)}:s=${W}x${H}:r=${RENDER_FPS}`);
      graph.push(`[${k}:v]setsar=1,format=yuv420p,trim=duration=${D},setpts=PTS-STARTPTS[v${i}]`);
    }
    return `[v${i}]`;
  });
  if (spec.endCard) {
    const c = spec.endCard;
    const D = fix(c.durationMs / 1000);
    const box = Math.round((Math.min(W, H) * END_CARD_LOGO_SHARE) / 2) * 2;
    const bg = input++;
    args.push("-f", "lavfi", "-t", D, "-i", `color=c=0x${c.color.slice(1)}:s=${W}x${H}:r=${RENDER_FPS}`);
    const logo = input++;
    args.push(...net, "-loop", "1", "-framerate", String(RENDER_FPS), "-t", D, "-i", c.logoUrl);
    graph.push(`[${logo}:v]scale=${box}:${box}:force_original_aspect_ratio=decrease,format=rgba[logo]`);
    graph.push(
      `[${bg}:v]setsar=1,format=yuv420p[endbg];[endbg][logo]overlay=x=(W-w)/2:y=(H-h)/2:format=auto,format=yuv420p,` +
        `trim=duration=${D},setpts=PTS-STARTPTS[vend]`,
    );
    labels.push("[vend]");
  }
  graph.push(`${labels.join("")}concat=n=${labels.length}:v=1:a=0[vcat]`);

  // Captions: one drawtext per shot with text, shown over its shot, bottom third, on a dark box.
  const size = Math.round(Math.min(W, H) * 0.045);
  const maxChars = Math.max(12, Math.floor((W * 0.84) / (size * 0.55)));
  const draws: string[] = [];
  let at = 0;
  // Each line is a drawtext of its own: ffmpeg 8 shapes text with HarfBuzz and draws a line break inside one text as
  // a missing glyph (a box at the end of every wrapped line). The lines stack around 80% of the height.
  const border = Math.round(size * 0.3);
  const lineH = Math.round(size * 1.3 + 2 * border);
  spec.shots.forEach((s, i) => {
    const lines = wrapCaption(s.caption, maxChars).split("\n").filter(Boolean);
    const top = (lines.length * lineH) / 2;
    lines.forEach((line, j) => {
      const path = `${workdir}/caption-${i}-${j}.txt`;
      files.push({ path, content: line });
      draws.push(
        `drawtext=fontfile=${quoted(fontfile)}:textfile=${quoted(path)}:expansion=none:fontsize=${size}:fontcolor=white` +
          `:box=1:boxcolor=black@0.55:boxborderw=${border}:x=(w-text_w)/2:y=h*0.80-${top}+${j * lineH}` +
          `:enable='between(t,${fix(at / 1000)},${fix((at + s.durationMs) / 1000)})'`,
      );
    });
    at += s.durationMs;
  });
  graph.push(draws.length ? `[vcat]${draws.join(",")}[vout]` : `[vcat]null[vout]`);

  // Audio: a silent bed the length of the cut, the voice-over lines at their place, and the ducked music.
  const fmt = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo";
  const base = input++;
  args.push("-f", "lavfi", "-t", T, "-i", "anullsrc=r=48000:cl=stereo");
  const mix = [`[${base}:a]`];
  spec.voice.forEach((v, j) => {
    const k = input++;
    args.push(...net, "-t", fix(v.durationMs / 1000), "-i", v.url);
    graph.push(`[${k}:a]${fmt},atrim=duration=${fix(v.durationMs / 1000)},asetpts=PTS-STARTPTS,adelay=${v.startMs}:all=1[vo${j}]`);
    mix.push(`[vo${j}]`);
  });
  if (spec.music) {
    const k = input++;
    const m = spec.music;
    args.push(...net, "-stream_loop", "-1", "-t", T, "-i", m.url);
    const duck = duckExpression(speechOf(spec.voice), m.rampMs);
    graph.push(`[${k}:a]${fmt},atrim=duration=${T},asetpts=PTS-STARTPTS,volume='pow(10,(${fix(m.gainDb)}+(${fix(m.duckDb)})*(${duck}))/20)':eval=frame[mus]`);
    mix.push("[mus]");
  }
  graph.push(mix.length > 1 ? `${mix.join("")}amix=inputs=${mix.length}:duration=first:normalize=0[aout]` : `${mix[0]}anull[aout]`);

  const output = `${workdir}/out.mp4`;
  args.push(
    "-filter_complex",
    graph.join(";"),
    "-map",
    "[vout]",
    "-map",
    "[aout]",
    "-c:v",
    "libx264",
    "-preset",
    "veryfast",
    "-crf",
    "20",
    "-pix_fmt",
    "yuv420p",
    "-r",
    String(RENDER_FPS),
    "-c:a",
    "aac",
    "-b:a",
    "160k",
    "-ar",
    "48000",
    "-t",
    T,
    "-movflags",
    "+faststart",
    "-progress",
    "pipe:1",
    "-nostats",
    output,
  );
  return { args, files, output, durationMs: totalMs };
}

/** The share done, 0 to 100, from ffmpeg's `-progress` output so far; null when it says nothing new. */
export function parseProgress(chunk: string, durationMs: number): number | null {
  let pct: number | null = null;
  for (const line of chunk.split("\n")) {
    const m = /^out_time_(?:us|ms)=(\d+)/.exec(line.trim());
    if (m && durationMs > 0) pct = Math.max(0, Math.min(99, Math.floor(Number(m[1]) / 1000 / durationMs * 100)));
    if (line.trim() === "progress=end") pct = 100;
  }
  return pct;
}

// ---- the queue ----------------------------------------------------------------------------------------------------

export type JobStatus = "queued" | "running" | "done" | "failed";

export interface JobView {
  id: string;
  status: JobStatus;
  progress: number;
  error: string | null;
  bytes: number | null;
}

export interface QueueOptions {
  /** Jobs cut at once: 1 or 2, whatever is asked; ffmpeg takes every core it is given. */
  concurrency: number;
  /** Jobs that may wait; past it a submission is refused, so the caller retries later. */
  maxQueued: number;
  run: (spec: RenderSpec, progress: (pct: number) => void) => Promise<{ bytes: number }>;
  /** Told of every change of a job, for the callback to the app. */
  onChange?: (job: JobView) => void;
  /** Finished jobs kept to answer a status read. */
  keep?: number;
}

export const clampConcurrency = (n: number) => (Number.isFinite(n) ? Math.max(1, Math.min(2, Math.floor(n))) : 1);

export type Submitted = { accepted: true; job: JobView; duplicate: boolean } | { accepted: false; reason: "full" };

export class RenderQueue {
  readonly concurrency: number;
  private readonly opts: QueueOptions;
  private readonly jobs = new Map<string, JobView>();
  private readonly waiting: RenderSpec[] = [];
  private running = 0;
  private idleWaiters: (() => void)[] = [];

  constructor(opts: QueueOptions) {
    this.opts = opts;
    this.concurrency = clampConcurrency(opts.concurrency);
  }

  /** Queue a job; the same id twice is the same job (a retried request does not cut twice). */
  submit(spec: RenderSpec): Submitted {
    const known = this.jobs.get(spec.id);
    if (known) return { accepted: true, job: { ...known }, duplicate: true };
    if (this.waiting.length >= Math.max(0, this.opts.maxQueued) && this.running >= this.concurrency) return { accepted: false, reason: "full" };
    const job: JobView = { id: spec.id, status: "queued", progress: 0, error: null, bytes: null };
    this.jobs.set(spec.id, job);
    this.waiting.push(spec);
    this.tell(job);
    this.pump();
    return { accepted: true, job: { ...job }, duplicate: false };
  }

  status(id: string): JobView | null {
    const j = this.jobs.get(id);
    return j ? { ...j } : null;
  }

  stats(): { running: number; queued: number; concurrency: number } {
    return { running: this.running, queued: this.waiting.length, concurrency: this.concurrency };
  }

  /** Resolves when nothing runs and nothing waits (tests, and a graceful stop). */
  idle(): Promise<void> {
    if (!this.running && !this.waiting.length) return Promise.resolve();
    return new Promise((resolve) => this.idleWaiters.push(resolve));
  }

  private tell(job: JobView) {
    try {
      this.opts.onChange?.({ ...job });
    } catch {
      // a listener that throws does not stop the queue
    }
  }

  private pump() {
    while (this.running < this.concurrency && this.waiting.length) {
      const spec = this.waiting.shift()!;
      const job = this.jobs.get(spec.id)!;
      this.running++;
      job.status = "running";
      this.tell(job);
      let last = 0;
      this.opts
        .run(spec, (pct) => {
          const p = Math.max(0, Math.min(99, Math.floor(pct)));
          if (p > last) {
            last = p;
            job.progress = p;
            this.tell(job);
          }
        })
        .then(
          (r) => {
            job.status = "done";
            job.progress = 100;
            job.bytes = r.bytes;
          },
          (e: unknown) => {
            job.status = "failed";
            job.error = (e instanceof Error ? e.message : String(e)).slice(0, 500);
          },
        )
        .finally(() => {
          this.running--;
          this.tell(job);
          this.prune();
          this.pump();
          if (!this.running && !this.waiting.length) for (const w of this.idleWaiters.splice(0)) w();
        });
    }
  }

  private prune() {
    const keep = this.opts.keep ?? 200;
    const done = [...this.jobs.values()].filter((j) => j.status === "done" || j.status === "failed");
    for (const j of done.slice(0, Math.max(0, done.length - keep))) this.jobs.delete(j.id);
  }
}
