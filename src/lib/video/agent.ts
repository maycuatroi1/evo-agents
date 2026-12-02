import type { CallResult } from "../connectors/service";
import { ADAPTER_CONNECTORS, defaultRoute, type ConnectorModel, type RouteTarget } from "../connectors/registry";
import { inspectText, type HubCall } from "../dlp";
import type { Inspection } from "../dlp-kinds";
import { translator, type Translate } from "../i18n";
import {
  DEFAULT_SHOT_MS,
  MAX_SHOT_MS,
  MIN_SHOT_MS,
  TimelineError,
  addShot,
  currentVersion,
  layout,
  pushVersion,
  setVoice,
  speechMs,
  speechSegments,
  type Aspect,
  type Media,
  type ShotVersion,
  type Timeline,
  type VoiceLine,
} from "./timeline";

// The crew's work on a cut. Visual makes, extends and remakes shots through a video connector, Producer reads the
// voice-over through a voice connector; every prompt goes through the space's DLP policy on the hub first and only
// the text the policy lets out goes on, which is what the shot panel shows afterwards. A prompt the policy blocks
// reaches no connector and changes nothing. The call itself is a governed one (src/lib/connectors/service.ts): the
// route of the task (or the connector the person picked, under the route's ceiling and cap), the approvals, the
// space's switch, the caps, sandbox without a key, the call log. A refused call changes nothing and says why in the
// tool lines; a long provider job puts the shot on the cut as generating, and the job's asset takes its place when the
// job settles (./jobs.ts). Each operation answers the new timeline and the tool lines the crew's reply shows.

export type MediaCapability = "video" | "voice";

/** The route tasks Video calls, by capability. */
export const VIDEO_SLOTS: Record<MediaCapability, string> = { video: "visual.video_shot", voice: "producer.voice_over" };

/** One governed call as Video makes it: the task, the model picked (none: the route's), the inspected prompt. */
export interface VideoCall {
  slot: string;
  target: RouteTarget | null;
  prompt: string;
  /** The inspection Video already made, so the call does not inspect again. */
  inspected: Inspection;
  request: { aspectRatio?: string; durationS?: number; voice?: string };
}

export interface VideoDeps {
  hub: HubCall;
  project: string;
  /** `governedCall` with the campaign, the space and the person filled in. */
  call: (c: VideoCall) => Promise<CallResult>;
  /** The tool lines' words, in the person's language. */
  t?: Translate;
  now?: () => Date;
  newId?: () => string;
}

export type CrewAgent = "visual" | "producer";

/** One tool call of the crew's reply, as the thread shows it: "runway.extend shot 3, +1.5 s". */
export interface ToolLine {
  agent: CrewAgent | "compliance" | "brand" | "lead";
  tool: string;
  summary: string;
  result?: string;
  tone?: "ok" | "warn" | "bad";
  ms?: number;
}

export interface OpResult {
  /** The timeline the operation made from the one it read. */
  timeline: Timeline;
  /** The same change made again on the cut as it is when it is saved: what another person changed while the
   * connector worked is kept. Throws a TimelineError when that is no longer possible (the shot was removed). */
  apply: (fresh: Timeline) => Timeline;
  lines: ToolLine[];
  /** The agent that answers in the thread. */
  agent: CrewAgent;
  /** What was blocked by the DLP policy, by shot; empty when everything went out. */
  blocked: { shotId: string | null; inspection: Inspection }[];
  /** What the gate refused (approvals, the space's switch, the data level, a cap), by shot, with why. */
  refused: { shotId: string | null; message: string }[];
  /** The shots or voice-over lines left generating on a provider's long job. */
  pending: number;
  /** The shot the operation made or changed, for the screen to select. */
  shotId: string | null;
}

const OUTPUT: Record<MediaCapability, ConnectorModel["output"]> = { video: "video", voice: "audio" };

/** The registry's connectors with a model of the capability, each with the model Video calls on it: the first. */
export function connectorsOf(capability: MediaCapability): { id: string; label: string; model: string }[] {
  return ADAPTER_CONNECTORS.flatMap((c) => {
    // A music connector has audio models too, but it does not read captions aloud.
    if (capability === "voice" && c.capability === "music") return [];
    const m = c.models.find((x) => x.output === OUTPUT[capability]);
    return m ? [{ id: c.id, label: c.name, model: m.id }] : [];
  });
}

/** The model a request names, or null for the route's own. */
function targetOf(capability: MediaCapability, requested?: string): RouteTarget | null {
  if (!requested) return null;
  const c = connectorsOf(capability).find((x) => x.id === requested);
  if (!c) throw new TimelineError(400, `${requested} does not make ${capability}`);
  return { connector: c.id, model: c.model };
}

/** The connector a call went to, or would have: what its tool line is named after. */
function nameOf(r: CallResult, target: RouteTarget | null, capability: MediaCapability): string {
  if (r.status !== "blocked" && r.status !== "refused") return r.target.connector;
  return target?.connector ?? (r.status === "refused" ? r.skipped[0]?.target.connector : undefined) ?? defaultRoute(VIDEO_SLOTS[capability]).primary?.connector ?? capability;
}

const findings = (i: Inspection) => i.findings.map((f) => ({ kind: f.kind, count: f.count }));
const dlpLine = (i: Inspection, what: string): ToolLine => ({
  agent: "compliance",
  tool: "dlp.inspect",
  summary: what,
  result: i.blocked ? "blocked" : i.findings.length ? `masked ${i.findings.map((f) => `${f.kind} x${f.count}`).join(", ")}` : "clean",
  tone: i.blocked ? "bad" : i.findings.length ? "warn" : "ok",
});

type Made = Extract<CallResult, { status: "ok" | "sandbox" | "pending" }>;

/** The media a governed call answered: the asset it stored, a live https address, the sandbox's deterministic
 * reference, or the long job it left running. */
function mediaOf(r: Made): Media {
  if (r.status === "pending" && r.jobId) return { kind: "job", jobId: r.jobId };
  if (r.assetIds[0]) return { kind: "asset", assetId: r.assetIds[0] };
  if (r.url && r.url.startsWith("https://")) return { kind: "url", url: r.url };
  return { kind: "sandbox", ref: (r.url ?? `sandbox://${r.target.connector}/none`).replace(/^sandbox:\/\//, "").slice(0, 300) };
}

const same = (x: Timeline) => x;
const clampShot = (ms: number) => Math.max(MIN_SHOT_MS, Math.min(MAX_SHOT_MS, Math.round(ms)));

type Sent = { status: "blocked"; inspection: Inspection } | { status: "refused"; inspection: Inspection; message: string; connector: string } | { status: "made"; inspection: Inspection; r: Made; ms: number };

class Ops {
  private readonly now: () => Date;
  private readonly newId: () => string;
  private readonly t: Translate;
  constructor(private readonly d: VideoDeps) {
    this.now = d.now ?? (() => new Date());
    this.newId = d.newId ?? (() => crypto.randomUUID());
    this.t = d.t ?? translator("en");
  }

  /** Inspect, then make the governed call with what the policy lets out; times the call. */
  private async send(capability: MediaCapability, target: RouteTarget | null, text: string, request: VideoCall["request"]): Promise<Sent> {
    const inspection = await inspectText(this.d.hub, this.d.project, text);
    if (inspection.blocked) return { status: "blocked", inspection };
    const start = this.now().getTime();
    const r = await this.d.call({ slot: VIDEO_SLOTS[capability], target, prompt: inspection.text, inspected: inspection, request });
    if (r.status === "blocked") return { status: "blocked", inspection: r.inspection };
    if (r.status === "refused") return { status: "refused", inspection, message: r.message, connector: nameOf(r, target, capability) };
    return { status: "made", inspection, r, ms: this.now().getTime() - start };
  }

  /** The tool lines of a call that went out: a fallback first when it took one, then the call with its mode. */
  private madeLines(agent: CrewAgent, r: Made, tool: string, summary: string, ms: number): ToolLine[] {
    const lines: ToolLine[] = [];
    if (r.fallbackFrom) {
      lines.push({ agent, tool: "route.fallback", summary: `${r.fallbackFrom.target.connector} > ${r.target.connector}`, result: r.fallbackFrom.message.slice(0, 200), tone: "warn" });
    }
    const result = r.status === "pending" ? `${r.mode}, ${this.t("video.tool.pending")}` : r.mode;
    lines.push({ agent, tool: `${r.target.connector}.${tool}`, summary, result, tone: r.status === "pending" ? "warn" : "ok", ms });
    return lines;
  }

  private refusedLine(agent: CrewAgent, connector: string, tool: string, summary: string, message: string): ToolLine {
    return { agent, tool: `${connector}.${tool}`, summary, result: `${this.t("video.tool.refused")}: ${message.slice(0, 200)}`, tone: "bad" };
  }

  private version(op: ShotVersion["op"], agent: CrewAgent, r: Made, durationMs: number, inspection: Inspection, note?: string): Omit<ShotVersion, "n"> {
    return {
      op,
      agent,
      connector: r.target.connector,
      mode: r.mode,
      prompt: inspection.text,
      media: mediaOf(r),
      durationMs: clampShot(durationMs),
      findings: findings(inspection),
      ...(note ? { note: note.slice(0, 2000) } : {}),
      at: this.now().toISOString(),
    };
  }

  private none(t: Timeline, agent: CrewAgent, lines: ToolLine[], shotId: string | null, sent: Sent): OpResult {
    return {
      timeline: t,
      apply: same,
      lines,
      agent,
      blocked: sent.status === "blocked" ? [{ shotId, inspection: sent.inspection }] : [],
      refused: sent.status === "refused" ? [{ shotId, message: sent.message }] : [],
      pending: 0,
      shotId,
    };
  }

  async generate(t: Timeline, input: { brief: string; title?: string; caption?: string; aspect: Aspect; connector?: string; durationMs?: number; at?: number }): Promise<OpResult> {
    const target = targetOf("video", input.connector);
    const durationMs = clampShot(input.durationMs ?? DEFAULT_SHOT_MS);
    const text = [`Video shot, ${input.aspect}, ${durationMs / 1000} s.`, input.brief.trim()].join("\n");
    const sent = await this.send("video", target, text, { aspectRatio: input.aspect, durationS: Math.ceil(durationMs / 1000) });
    const lines: ToolLine[] = [dlpLine(sent.inspection, "shot prompt")];
    const summary = `shot ${t.shots.length + 1}, ${durationMs / 1000} s`;
    if (sent.status === "refused") lines.push(this.refusedLine("visual", sent.connector, "generate", summary, sent.message));
    if (sent.status !== "made") return this.none(t, "visual", lines, null, sent);
    const id = this.newId();
    const v: ShotVersion = { ...this.version("generate", "visual", sent.r, durationMs, sent.inspection), n: 1 };
    const shot = {
      id,
      title: (input.title ?? firstWords(input.brief, 5)).slice(0, 120),
      caption: (input.caption ?? "").slice(0, 500),
      brief: input.brief.trim().slice(0, 2000),
      version: v,
      at: input.at,
    };
    const apply = (x: Timeline) => addShot(x, shot);
    const timeline = apply(t);
    const n = timeline.shots.findIndex((s) => s.id === id) + 1;
    lines.push(...this.madeLines("visual", sent.r, "generate", `shot ${n}, ${durationMs / 1000} s`, sent.ms));
    return { timeline, apply, lines, agent: "visual", blocked: [], refused: [], pending: sent.r.status === "pending" ? 1 : 0, shotId: id };
  }

  async extend(t: Timeline, input: { shotId: string; ms: number; connector?: string }): Promise<OpResult> {
    const placed = layout(t).find((s) => s.id === input.shotId);
    if (!placed) throw new TimelineError(404, `no shot ${input.shotId} on this cut`);
    const cur = currentVersion(placed);
    const target = targetOf("video", input.connector ?? sameConnector(cur.connector));
    const add = Math.round(input.ms);
    if (add <= 0) throw new TimelineError(400, "extend by a positive time");
    if (placed.durationMs + add > MAX_SHOT_MS) throw new TimelineError(422, `a shot runs at most ${MAX_SHOT_MS / 1000} s`);
    const text = [`Extend this video shot by ${add / 1000} s, same subject, framing and motion.`, `Shot: ${cur.prompt}`].join("\n");
    const sent = await this.send("video", target, text, { durationS: Math.ceil((placed.durationMs + add) / 1000) });
    const lines: ToolLine[] = [dlpLine(sent.inspection, `shot ${placed.index + 1} prompt`)];
    const summary = `shot ${placed.index + 1}, +${add / 1000} s`;
    if (sent.status === "refused") lines.push(this.refusedLine("visual", sent.connector, "extend", summary, sent.message));
    if (sent.status !== "made") return this.none(t, "visual", lines, placed.id, sent);
    const made = this.version("extend", "visual", sent.r, placed.durationMs + add, sent.inspection);
    const apply = (x: Timeline) => pushVersion(x, placed.id, made).timeline;
    const timeline = apply(t);
    lines.push(...this.madeLines("visual", sent.r, "extend", summary, sent.ms));
    return { timeline, apply, lines, agent: "visual", blocked: [], refused: [], pending: sent.r.status === "pending" ? 1 : 0, shotId: placed.id };
  }

  async replace(t: Timeline, input: { shotId: string; instruction: string; connector?: string }): Promise<OpResult> {
    const placed = layout(t).find((s) => s.id === input.shotId);
    if (!placed) throw new TimelineError(404, `no shot ${input.shotId} on this cut`);
    const cur = currentVersion(placed);
    const target = targetOf("video", input.connector ?? sameConnector(cur.connector));
    const text = [`Video shot, ${placed.durationMs / 1000} s.`, `Shot: ${placed.brief || cur.prompt}`, `Change: ${input.instruction.trim()}`].join("\n");
    const sent = await this.send("video", target, text, { durationS: Math.ceil(placed.durationMs / 1000) });
    const lines: ToolLine[] = [dlpLine(sent.inspection, `shot ${placed.index + 1} prompt`)];
    if (sent.status === "refused") lines.push(this.refusedLine("visual", sent.connector, "generate", `shot ${placed.index + 1}`, sent.message));
    if (sent.status !== "made") return this.none(t, "visual", lines, placed.id, sent);
    const made = this.version("replace", "visual", sent.r, placed.durationMs, sent.inspection, input.instruction);
    const apply = (x: Timeline) => pushVersion(x, placed.id, made).timeline;
    const { timeline, version } = pushVersion(t, placed.id, made);
    lines.push(...this.madeLines("visual", sent.r, "generate", `shot ${placed.index + 1}, v${version.n}`, sent.ms));
    return { timeline, apply, lines, agent: "visual", blocked: [], refused: [], pending: sent.r.status === "pending" ? 1 : 0, shotId: placed.id };
  }

  /** Producer reads each caption as the voice-over of its shot (all shots, or the ones named), then the music is
   * lowered under the voice. A caption the policy blocks, or a call the gate refuses, keeps its shot's earlier line,
   * if it had one. */
  async voice(t: Timeline, input: { shotIds: string[] | null; voice: string; connector?: string }): Promise<OpResult> {
    const target = targetOf("voice", input.connector);
    const placed = layout(t).filter((s) => (input.shotIds ? input.shotIds.includes(s.id) : true) && s.caption.trim());
    if (!placed.length) throw new TimelineError(422, "no caption to read: write the captions first");
    const lines: ToolLine[] = [];
    const blocked: OpResult["blocked"] = [];
    const refused: OpResult["refused"] = [];
    const made: VoiceLine[] = [];
    const done: string[] = [];
    let pending = 0;
    for (const s of placed) {
      // What a voice model gets is what it reads aloud: the caption alone, the voice goes as a parameter.
      const text = s.caption.trim();
      const sent = await this.send("voice", target, text, { voice: input.voice });
      lines.push(dlpLine(sent.inspection, `shot ${s.index + 1} voice-over`));
      const summary = `shot ${s.index + 1}, ${input.voice}`;
      if (sent.status === "blocked") {
        blocked.push({ shotId: s.id, inspection: sent.inspection });
        continue;
      }
      if (sent.status === "refused") {
        refused.push({ shotId: s.id, message: sent.message });
        lines.push(this.refusedLine("producer", sent.connector, "tts", summary, sent.message));
        continue;
      }
      const offsetMs = Math.min(300, Math.floor(s.durationMs / 10));
      const durationMs = Math.max(100, Math.min(s.durationMs - offsetMs - 100, speechMs(s.caption)));
      made.push({
        id: this.newId(),
        shotId: s.id,
        text: s.caption.trim(),
        offsetMs,
        durationMs,
        connector: sent.r.target.connector,
        voice: input.voice,
        mode: sent.r.mode,
        prompt: sent.inspection.text,
        media: mediaOf(sent.r),
        at: this.now().toISOString(),
      });
      done.push(s.id);
      if (sent.r.status === "pending") pending++;
      lines.push(...this.madeLines("producer", sent.r, "tts", summary, sent.ms));
    }
    if (!done.length) return { timeline: t, apply: same, lines, agent: "producer", blocked, refused, pending, shotId: null };
    const apply = (x: Timeline) => {
      const present = new Set(x.shots.map((s) => s.id));
      return setVoice(x, done, made.filter((v) => present.has(v.shotId)));
    };
    const timeline = apply(t);
    const segments = speechSegments(timeline);
    lines.push({ agent: "producer", tool: "audio.duck", summary: `music ${timeline.music.duckDb} dB under VO`, result: `${segments.length} lines` });
    return { timeline, apply, lines, agent: "producer", blocked, refused, pending, shotId: null };
  }
}

/** The shot's own connector for a remake, while the registry still has it as a video connector; else the route's. */
function sameConnector(id: string): string | undefined {
  return connectorsOf("video").some((c) => c.id === id) ? id : undefined;
}

export function videoOps(d: VideoDeps) {
  return new Ops(d);
}

/** The shots of a storyboard's text: one per non-empty line; "Title: what it shows | caption" when the line has them. */
export function storyboardShots(body: string): { title: string; brief: string; caption: string }[] {
  return body
    .split(/\r?\n/)
    .map((l) => l.replace(/^\s*(?:[-*]|\d+[.)])\s*/, "").trim())
    .filter(Boolean)
    .slice(0, 20)
    .map((line) => {
      const [main = "", caption = ""] = line.split("|").map((p) => p.trim());
      const m = /^([^:]{1,60}):\s*(.+)$/.exec(main);
      return { title: (m ? m[1]! : firstWords(main, 5)).trim(), brief: (m ? m[2]! : main).trim(), caption };
    });
}

function firstWords(s: string, n: number): string {
  return s.trim().split(/\s+/).slice(0, n).join(" ");
}
