import type { Db } from "@/db/client";
import type { ThreadStore } from "../agui/store";
import type { Connector } from "../ai/connectors";
import type { Campaign } from "../create/store";
import type { HubCall } from "../dlp";
import type { Translate } from "../i18n";
import { storyboardShots, videoOps, type OpResult, type ToolLine } from "./agent";
import type { VideoCommand } from "./commands";
import { addPin, changeCut, storyboardOf, type CutRow } from "./store";
import { postExchange } from "./thread";
import { TimelineError, layout, readTimeline, timecode, type Aspect, type Timeline } from "./timeline";

// One request to the crew on the Video screen, end to end: the operation through the connectors (after DLP), the
// change saved on the cut, and the exchange written to the campaign's thread in the person's language.

export interface VideoContext {
  db: Db;
  campaign: Campaign;
  cut: CutRow;
  memberId: string;
  /** The person's login, as the thread names them. */
  person: string;
  hub: HubCall;
  connector: (id: string) => Connector | null;
  thread: ThreadStore<unknown, unknown>;
  t: Translate;
}

export type CrewRequest = VideoCommand & { connector?: string; voice?: string; text?: string };

export interface CrewAnswer {
  cut: CutRow;
  shotId: string | null;
  blocked: number;
  pinId: string | null;
}

/** Shots a build makes at most at once: each is a connector call. */
export const BUILD_MAX = 12;

const aspectOf = (cut: CutRow): Aspect => (cut.aspect === "1:1" || cut.aspect === "16:9" ? cut.aspect : "9:16");

export async function askCrew(ctx: VideoContext, req: CrewRequest): Promise<CrewAnswer> {
  const { t } = ctx;
  const timeline = readTimeline(ctx.cut.timeline);
  const ops = videoOps({ hub: ctx.hub, project: ctx.campaign.hubProject ?? "", connector: ctx.connector });
  const said = req.text?.trim() ? { name: ctx.person, text: req.text.trim().slice(0, 4000) } : null;
  const post = (agent: string, reply: string, lines: ToolLine[]) => postExchange(ctx.thread, { user: said, agent, reply, lines });

  if (req.op === "pin") {
    const pinId = await addPin(ctx.db, ctx.cut.id, { timeMs: Math.max(0, Math.round(req.atMs)), body: req.body.slice(0, 2000), memberId: ctx.memberId });
    await post("producer", t("video.reply.pinned", { time: timecode(req.atMs) }), []);
    return { cut: ctx.cut, shotId: null, blocked: 0, pinId };
  }

  let results: OpResult[];
  if (req.op === "build") {
    const board = await storyboardOf(ctx.db, ctx.campaign.id);
    const shots = board ? storyboardShots(board).slice(0, BUILD_MAX) : [];
    if (!shots.length) {
      await post("visual", t("video.reply.noStoryboard"), []);
      return { cut: ctx.cut, shotId: null, blocked: 0, pinId: null };
    }
    results = [];
    let cur: Timeline = timeline;
    for (const s of shots) {
      const r = await ops.generate(cur, { brief: s.brief, title: s.title, caption: s.caption, aspect: aspectOf(ctx.cut), connector: req.connector });
      results.push(r);
      cur = r.timeline;
    }
  } else if (req.op === "generate") {
    results = [await ops.generate(timeline, { brief: req.brief, aspect: aspectOf(ctx.cut), connector: req.connector })];
  } else if (req.op === "extend") {
    results = [await ops.extend(timeline, { shotId: req.shotId, ms: req.ms, connector: req.connector })];
  } else if (req.op === "replace") {
    results = [await ops.replace(timeline, { shotId: req.shotId, instruction: req.instruction, connector: req.connector })];
  } else {
    results = [await ops.voice(timeline, { shotIds: req.shotIds, voice: req.voice ?? "warm, female, vi-VN", connector: req.connector })];
  }

  const blocked = results.reduce((a, r) => a + r.blocked.length, 0);
  const changed = results.filter((r) => r.timeline !== timeline && r.apply);
  let cut = ctx.cut;
  if (changed.length) cut = await changeCut(ctx.db, ctx.cut.id, (fresh) => ({ timeline: changed.reduce((x, r) => r.apply(x), fresh) }));
  const after = readTimeline(cut.timeline);
  const last = results[results.length - 1]!;
  const lines = results.flatMap((r) => r.lines);
  const n = last.shotId ? layout(after).findIndex((s) => s.id === last.shotId) + 1 : 0;

  let reply: string;
  if (blocked && blocked === results.length && req.op !== "voice") reply = t("video.reply.blocked");
  else if (req.op === "build") reply = t("video.reply.built", { count: results.length - blocked });
  else if (req.op === "generate") reply = t("video.reply.generated", { n });
  else if (req.op === "extend") reply = t("video.reply.extended", { n, s: req.ms / 1000 });
  else if (req.op === "replace") reply = t("video.reply.replaced", { n, v: after.shots.find((s) => s.id === last.shotId)?.current ?? 1 });
  else reply = blocked ? t("video.reply.voicedSome", { count: after.voice.length, blocked }) : t("video.reply.voiced", { count: after.voice.length });
  if (blocked && req.op === "build") reply = `${reply} ${t("video.reply.blockedSome", { count: blocked })}`;

  await post(last.agent, reply, lines);
  return { cut, shotId: last.shotId, blocked, pinId: null };
}

export { TimelineError };
