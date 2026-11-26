import { CONNECTORS, type Capability, type ConnectorId } from "../ai/catalog";
import type { Connector, Generation } from "../ai/connectors";
import { dispatchInspected, type HubCall } from "../dlp";
import type { Inspection } from "../dlp-kinds";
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
// the text the policy lets out reaches the connector, which is what the shot panel shows afterwards. A prompt the
// policy blocks reaches no connector and changes nothing. Each operation answers the new timeline and the tool lines
// the crew's reply shows in the thread. The connectors are the interface of src/lib/ai/connectors.ts: sandbox
// stand-ins until the adapters are configured.

export interface VideoDeps {
  hub: HubCall;
  project: string;
  /** The connector `id` as this environment runs it. */
  connector: (id: string) => Connector | null;
  now?: () => Date;
  newId?: () => string;
}

export type CrewAgent = "visual" | "producer";

/** One tool call of the crew's reply, as the thread shows it: "runway.extend shot 3, +1.5 s". */
export interface ToolLine {
  agent: CrewAgent | "compliance" | "brand";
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
  /** The shot the operation made or changed, for the screen to select. */
  shotId: string | null;
}

/** The connectors of a capability, with the one an operation uses when none is asked for first. */
export function connectorsOf(capability: Capability): ConnectorId[] {
  return CONNECTORS.filter((c) => c.capability === capability).map((c) => c.id);
}

function pick(d: VideoDeps, capability: Capability, requested?: string): Connector {
  const ids = connectorsOf(capability);
  if (requested && !ids.includes(requested as ConnectorId)) throw new TimelineError(400, `${requested} does not make ${capability}`);
  const order = requested ? [requested] : ids;
  const made = order.map((id) => d.connector(id)).filter((c): c is Connector => c !== null && c.capability === capability);
  // With none asked for, a live connector wins over a sandbox one.
  const c = made.find((x) => x.mode === "live") ?? made[0];
  if (!c) throw new TimelineError(503, `no ${capability} connector is available`);
  return c;
}

const findings = (i: Inspection) => i.findings.map((f) => ({ kind: f.kind, count: f.count }));
const dlpLine = (i: Inspection, what: string): ToolLine => ({
  agent: "compliance",
  tool: "dlp.inspect",
  summary: what,
  result: i.blocked ? "blocked" : i.findings.length ? `masked ${i.findings.map((f) => `${f.kind} x${f.count}`).join(", ")}` : "clean",
  tone: i.blocked ? "bad" : i.findings.length ? "warn" : "ok",
});

/** The media a generation answered: a live https address, or the sandbox's deterministic reference. */
function mediaOf(g: Generation): Media {
  if (g.url && g.url.startsWith("https://")) return { kind: "url", url: g.url };
  return { kind: "sandbox", ref: (g.url ?? `sandbox://${g.connector}/none`).replace(/^sandbox:\/\//, "").slice(0, 300) };
}

const same = (x: Timeline) => x;
const clampShot = (ms: number) => Math.max(MIN_SHOT_MS, Math.min(MAX_SHOT_MS, Math.round(ms)));

class Ops {
  private readonly now: () => Date;
  private readonly newId: () => string;
  constructor(private readonly d: VideoDeps) {
    this.now = d.now ?? (() => new Date());
    this.newId = d.newId ?? (() => crypto.randomUUID());
  }

  /** Inspect, then generate with what the policy lets out; times the connector. */
  private async send(c: Connector, text: string) {
    const start = this.now().getTime();
    const g = await dispatchInspected(this.d.hub, this.d.project, text, (cleared) => c.generate(cleared));
    return { g, ms: this.now().getTime() - start };
  }

  private version(op: ShotVersion["op"], agent: CrewAgent, c: Connector, prompt: string, gen: Generation, durationMs: number, inspection: Inspection, note?: string): Omit<ShotVersion, "n"> {
    return {
      op,
      agent,
      connector: c.id,
      mode: gen.mode,
      prompt,
      media: mediaOf(gen),
      durationMs: clampShot(durationMs),
      findings: findings(inspection),
      ...(note ? { note: note.slice(0, 2000) } : {}),
      at: this.now().toISOString(),
    };
  }

  async generate(t: Timeline, input: { brief: string; title?: string; caption?: string; aspect: Aspect; connector?: string; durationMs?: number; at?: number }): Promise<OpResult> {
    const c = pick(this.d, "video", input.connector);
    const durationMs = clampShot(input.durationMs ?? DEFAULT_SHOT_MS);
    const text = [`Video shot, ${input.aspect}, ${durationMs / 1000} s.`, input.brief.trim()].join("\n");
    const { g, ms } = await this.send(c, text);
    const lines: ToolLine[] = [dlpLine(g.inspection, "shot prompt")];
    if (g.status === "blocked") return { timeline: t, apply: same, lines, agent: "visual", blocked: [{ shotId: null, inspection: g.inspection }], shotId: null };
    const id = this.newId();
    const v: ShotVersion = { ...this.version("generate", "visual", c, g.inspection.text, g.result, durationMs, g.inspection), n: 1 };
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
    lines.push({ agent: "visual", tool: `${c.id}.generate`, summary: `shot ${n}, ${durationMs / 1000} s`, result: c.mode, ms });
    return { timeline, apply, lines, agent: "visual", blocked: [], shotId: id };
  }

  async extend(t: Timeline, input: { shotId: string; ms: number; connector?: string }): Promise<OpResult> {
    const placed = layout(t).find((s) => s.id === input.shotId);
    if (!placed) throw new TimelineError(404, `no shot ${input.shotId} on this cut`);
    const cur = currentVersion(placed);
    const c = pick(this.d, "video", input.connector ?? cur.connector);
    const add = Math.round(input.ms);
    if (add <= 0) throw new TimelineError(400, "extend by a positive time");
    if (placed.durationMs + add > MAX_SHOT_MS) throw new TimelineError(422, `a shot runs at most ${MAX_SHOT_MS / 1000} s`);
    const text = [`Extend this video shot by ${add / 1000} s, same subject, framing and motion.`, `Shot: ${cur.prompt}`].join("\n");
    const { g, ms } = await this.send(c, text);
    const lines: ToolLine[] = [dlpLine(g.inspection, `shot ${placed.index + 1} prompt`)];
    if (g.status === "blocked") return { timeline: t, apply: same, lines, agent: "visual", blocked: [{ shotId: placed.id, inspection: g.inspection }], shotId: placed.id };
    const made = this.version("extend", "visual", c, g.inspection.text, g.result, placed.durationMs + add, g.inspection);
    const apply = (x: Timeline) => pushVersion(x, placed.id, made).timeline;
    const timeline = apply(t);
    lines.push({ agent: "visual", tool: `${c.id}.extend`, summary: `shot ${placed.index + 1}, +${add / 1000} s`, result: c.mode, ms });
    return { timeline, apply, lines, agent: "visual", blocked: [], shotId: placed.id };
  }

  async replace(t: Timeline, input: { shotId: string; instruction: string; connector?: string }): Promise<OpResult> {
    const placed = layout(t).find((s) => s.id === input.shotId);
    if (!placed) throw new TimelineError(404, `no shot ${input.shotId} on this cut`);
    const cur = currentVersion(placed);
    const c = pick(this.d, "video", input.connector ?? cur.connector);
    const text = [`Video shot, ${placed.durationMs / 1000} s.`, `Shot: ${placed.brief || cur.prompt}`, `Change: ${input.instruction.trim()}`].join("\n");
    const { g, ms } = await this.send(c, text);
    const lines: ToolLine[] = [dlpLine(g.inspection, `shot ${placed.index + 1} prompt`)];
    if (g.status === "blocked") return { timeline: t, apply: same, lines, agent: "visual", blocked: [{ shotId: placed.id, inspection: g.inspection }], shotId: placed.id };
    const made = this.version("replace", "visual", c, g.inspection.text, g.result, placed.durationMs, g.inspection, input.instruction);
    const apply = (x: Timeline) => pushVersion(x, placed.id, made).timeline;
    const { timeline, version } = pushVersion(t, placed.id, made);
    lines.push({ agent: "visual", tool: `${c.id}.generate`, summary: `shot ${placed.index + 1}, v${version.n}`, result: c.mode, ms });
    return { timeline, apply, lines, agent: "visual", blocked: [], shotId: placed.id };
  }

  /** Producer reads each caption as the voice-over of its shot (all shots, or the ones named), then the music is
   * lowered under the voice. A caption the policy blocks keeps its shot's earlier line, if it had one. */
  async voice(t: Timeline, input: { shotIds: string[] | null; voice: string; connector?: string }): Promise<OpResult> {
    const c = pick(this.d, "voice", input.connector);
    const placed = layout(t).filter((s) => (input.shotIds ? input.shotIds.includes(s.id) : true) && s.caption.trim());
    if (!placed.length) throw new TimelineError(422, "no caption to read: write the captions first");
    const lines: ToolLine[] = [];
    const blocked: OpResult["blocked"] = [];
    const made: VoiceLine[] = [];
    const done: string[] = [];
    for (const s of placed) {
      const text = [`Voice: ${input.voice}.`, `Read: ${s.caption.trim()}`].join("\n");
      const { g, ms } = await this.send(c, text);
      lines.push(dlpLine(g.inspection, `shot ${s.index + 1} voice-over`));
      if (g.status === "blocked") {
        blocked.push({ shotId: s.id, inspection: g.inspection });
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
        connector: c.id,
        voice: input.voice,
        mode: g.result.mode,
        prompt: g.inspection.text,
        media: mediaOf(g.result),
        at: this.now().toISOString(),
      });
      done.push(s.id);
      lines.push({ agent: "producer", tool: `${c.id}.tts`, summary: `shot ${s.index + 1}, ${input.voice}`, result: c.mode, ms });
    }
    const apply = (x: Timeline) => {
      const present = new Set(x.shots.map((s) => s.id));
      return setVoice(x, done, made.filter((v) => present.has(v.shotId)));
    };
    const timeline = apply(t);
    if (done.length) {
      const segments = speechSegments(timeline);
      lines.push({ agent: "producer", tool: "audio.duck", summary: `music ${timeline.music.duckDb} dB under VO`, result: `${segments.length} lines` });
    }
    return { timeline, apply, lines, agent: "producer", blocked, shotId: null };
  }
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
