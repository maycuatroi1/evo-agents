import { z } from "zod";
import { answerWith, type AnsweredBy, type ModelAsk } from "../model/answer";
import { parseVideoCommand, type VideoCommand } from "./commands";
import { DEFAULT_SHOT_MS, MAX_EXTEND_MS, layout, shotIndexAt, timecode, totalMs, type Timeline } from "./timeline";

// A message to the crew on the Video screen, read by the model: Producer's task run of the space's hub project reads
// the cut (its shots with their times and captions), the playhead and the message, and answers one of the timeline
// operations the screen already has (build, generate, extend, replace, voice, pin). The answer is checked before it
// reaches the timeline: the schema, a shot the cut holds, an extension within the limit, a pin inside the cut. The
// rule reader (./commands.ts) reads the message when the model cannot.

const Shot = z.number().int().min(1).max(99);

const ModelCommand = z.discriminatedUnion("op", [
  z.object({ op: z.literal("build") }),
  z.object({ op: z.literal("generate"), brief: z.string().trim().min(1).max(2000) }),
  z.object({ op: z.literal("extend"), shot: Shot, seconds: z.number().positive().max(MAX_EXTEND_MS / 1000).optional() }),
  z.object({ op: z.literal("replace"), shot: Shot, instruction: z.string().trim().min(1).max(2000) }),
  z.object({ op: z.literal("voice"), shots: z.array(Shot).max(40).nullable().default(null) }),
  z.object({ op: z.literal("pin"), at_s: z.number().min(0).max(3600), body: z.string().trim().min(1).max(2000) }),
]);

/** The task Producer's run gets: the cut, the playhead, the message and the answer's shape. */
export function videoTask(text: string, t: Timeline, playheadMs: number): string {
  const placed = layout(t);
  const shots = placed.map((s) => `- shot ${s.index + 1} "${s.title}" ${timecode(s.startMs)} to ${timecode(s.endMs)}${s.caption ? `, caption "${s.caption}"` : ""}`).join("\n") || "(no shots yet)";
  const under = shotIndexAt(t, playheadMs);
  return [
    "You are the Producer of a brand's creative crew, editing the campaign's video cut with Visual.",
    "Read the person's message and pick the one operation on the cut it asks for.",
    "",
    `The cut (${(totalMs(t) / 1000).toFixed(1)} s):`,
    shots,
    `Playhead: ${timecode(playheadMs)}${under >= 0 ? `, on shot ${under + 1}` : ""}.`,
    "",
    "Person's message:",
    text.slice(0, 4000),
    "",
    "Operations: build (cut the storyboard into shots), generate (a new shot from a brief), extend (make a shot longer by",
    `up to ${MAX_EXTEND_MS / 1000} s), replace (make a shot again with a change), voice (read the voice-over of some shots, or all`,
    "with null), pin (a note at a second of the cut, for anything else). A shot not named is the one under the playhead.",
    "Answer with one JSON object only, one of:",
    '{"op": "build"} | {"op": "generate", "brief": "..."} | {"op": "extend", "shot": <n>, "seconds": <s>} |',
    '{"op": "replace", "shot": <n>, "instruction": "..."} | {"op": "voice", "shots": [<n>, ...] | null} |',
    '{"op": "pin", "at_s": <seconds>, "body": "..."}',
  ].join("\n");
}

/** The model's answer as an operation on this cut, or null when it does not hold. */
export function checkVideoCommand(json: unknown, t: Timeline): VideoCommand | null {
  const parsed = ModelCommand.safeParse(json);
  if (!parsed.success) return null;
  const c = parsed.data;
  const placed = layout(t);
  const shotId = (n: number) => placed[n - 1]?.id ?? null;
  switch (c.op) {
    case "build":
      return { op: "build" };
    case "generate":
      return { op: "generate", brief: c.brief };
    case "extend": {
      const id = shotId(c.shot);
      if (!id) return null;
      return { op: "extend", shotId: id, ms: Math.max(100, Math.min(MAX_EXTEND_MS, Math.round((c.seconds ?? DEFAULT_SHOT_MS / 2000) * 1000))) };
    }
    case "replace": {
      const id = shotId(c.shot);
      return id ? { op: "replace", shotId: id, instruction: c.instruction } : null;
    }
    case "voice": {
      if (!c.shots) return { op: "voice", shotIds: null };
      const ids = c.shots.map(shotId);
      if (ids.some((x) => !x)) return null;
      return { op: "voice", shotIds: [...new Set(ids as string[])] };
    }
    case "pin": {
      const atMs = Math.round(c.at_s * 1000);
      if (atMs > Math.max(totalMs(t), 0)) return null;
      return { op: "pin", atMs, body: c.body };
    }
  }
}

export type VideoAsk = Omit<ModelAsk<VideoCommand>, "task" | "check" | "who" | "title">;

/** What the message asks of the crew: the model's reading when the space has a hub project and it holds, the rule
 * reader's otherwise, and who read it. */
export async function readVideoCommand(text: string, t: Timeline, playheadMs: number, ask: VideoAsk): Promise<{ command: VideoCommand; by: AnsweredBy }> {
  const { value, by } = await answerWith<VideoCommand>(
    { ...ask, who: "producer", title: "Producer: a message on the Video screen", task: videoTask(text, t, playheadMs), input: { surface: "video", ...(ask.input ?? {}) }, check: (json) => checkVideoCommand(json, t) },
    () => parseVideoCommand(text, t, playheadMs),
  );
  return { command: value, by };
}
