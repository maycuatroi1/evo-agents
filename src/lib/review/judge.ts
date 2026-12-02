import { and, eq, sql } from "drizzle-orm";
import { z } from "zod";
import type { Db } from "@/db/client";
import { gateJudgements } from "@/db/schema";
import type { Kpi } from "../create/imc";
import type { Campaign } from "../create/store";
import { briefOf } from "../crew/campaign";
import type { HubCall } from "../dlp";
import { askModel, type ModelResult } from "../model/answer";
import { gateOf, isJudgement, PASS_SCORE, type GateKey } from "./gates";

// The judgement gates of the proposal: the review agent (the space's Brand Guardian profile) reads the brief, the live
// versions and the IMC plan's KPIs, and scores each enabled judgement gate 0 to 10 with a reason, in one task run of
// the space's hub project after the DLP inspection (model/answer.ts). A score of PASS_SCORE or more passes. Nothing
// counts until a person confirms the score or overrules it with a reason: the agent proposes, a person decides. With
// no hub project, a blocked task or no valid answer, nothing is kept and the gate stays unjudged.

const MAX_TEXT = 6000;
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}\n[cut at ${n} characters]` : s);

export const JudgementAnswerSchema = z.object({
  gates: z
    .array(
      z.object({
        gate: z.string(),
        score: z.number().min(0).max(10),
        reason: z.string().trim().min(1).max(1000),
      }),
    )
    .min(1),
});

export interface Scored {
  gate: GateKey;
  score: number;
  passed: boolean;
  reason: string;
}

/** The answer's scores of the gates asked, each once; null when a gate asked is missing or the shape is wrong. */
export function checkJudgements(json: unknown, asked: readonly GateKey[]): Scored[] | null {
  const got = JudgementAnswerSchema.safeParse(json);
  if (!got.success) return null;
  const out: Scored[] = [];
  for (const k of asked) {
    const g = got.data.gates.find((x) => x.gate === k);
    if (!g) return null;
    const score = Math.round(g.score);
    out.push({ gate: k, score, passed: score >= PASS_SCORE, reason: g.reason });
  }
  return out;
}

/** The review agent's task: what to score, how, and what it reads. */
export function judgeTask(input: { gates: readonly GateKey[]; brief: string; deliverables: string; formats: string[]; kpis: Kpi[] | null }): string {
  const lines = input.gates.map((k) => `- ${k}: ${gateOf(k).label}, ${gateOf(k).hint}`);
  const kpis = input.kpis?.length ? input.kpis.map((k) => `- ${k.name}: ${k.target} ${k.unit}${k.channel ? ` (${k.channel})` : ""}`).join("\n") : "none";
  return [
    "You review a creative proposal before a person signs it off. Score each gate below from 0 to 10, where",
    `${PASS_SCORE} or more means it passes, and give the reason in one or two sentences that name what in the work`,
    "decides it. Judge only from what you are given.",
    "",
    "## Gates",
    ...lines,
    "",
    "## Brief",
    clip(input.brief, MAX_TEXT),
    "",
    `## Live versions (${input.formats.join(", ") || "none"})`,
    clip(input.deliverables || "(no text)", MAX_TEXT),
    "",
    "## KPIs of the IMC plan",
    kpis,
    "",
    "## How to answer",
    'End with one JSON block: {"gates": [{"gate": "<key>", "score": 0-10, "reason": "..."}]}, one entry per gate above.',
  ].join("\n");
}

/** Ask the review agent to score `gates` on the live versions `heads`, and keep its scores, replacing earlier ones and
 * their confirmations. */
export async function askJudgements(
  db: Db,
  campaign: Campaign,
  hub: HubCall | null,
  input: { gates: readonly GateKey[]; heads: string[]; deliverables: string; formats: string[]; kpis: Kpi[] | null; askedBy: string | null },
  ask: typeof askModel = askModel,
): Promise<{ ok: true; scored: Scored[]; taskId: string } | { ok: false; reason: string }> {
  const gates = input.gates.filter(isJudgement);
  if (!gates.length) return { ok: false, reason: "no judgement gate is on for this campaign" };
  const task = judgeTask({ gates, brief: await briefOf(db, campaign), deliverables: input.deliverables, formats: input.formats, kpis: input.kpis });
  const out: ModelResult<Scored[]> = await ask({
    hub,
    project: campaign.hubProject,
    spaceSlug: campaign.space,
    who: "brand_guardian",
    title: `Review gates: ${campaign.title}`.slice(0, 200),
    task,
    input: { campaign: campaign.id, gates },
    check: (json) => checkJudgements(json, gates),
  });
  if (!out.ok) return { ok: false, reason: `the review agent did not answer (${out.by.reason}${out.by.detail ? `: ${out.by.detail}` : ""})` };
  for (const s of out.value) {
    const row = { heads: input.heads, score: s.score, passed: s.passed, reason: s.reason, taskId: out.by.taskId, askedBy: input.askedBy, confirmedBy: null, confirmedPassed: null, confirmNote: null, confirmedAt: null, createdAt: sql`now()` };
    await db
      .insert(gateJudgements)
      .values({ campaignId: campaign.id, gate: s.gate, ...row })
      .onConflictDoUpdate({ target: [gateJudgements.campaignId, gateJudgements.gate], set: row });
  }
  return { ok: true, scored: out.value, taskId: out.by.taskId };
}

/** A person's verdict on the agent's score: agree, or overrule with a reason. Only a score of the live versions. */
export async function confirmJudgement(
  db: Db,
  campaignId: string,
  input: { gate: GateKey; heads: string[]; by: string; agree: boolean; note?: string | null },
): Promise<{ ok: true; passed: boolean } | { ok: false; status: 404 | 409; error: string }> {
  const [j] = await db
    .select()
    .from(gateJudgements)
    .where(and(eq(gateJudgements.campaignId, campaignId), eq(gateJudgements.gate, input.gate)));
  if (!j) return { ok: false, status: 404, error: "the review agent has not scored this gate yet" };
  const same = j.heads.length === input.heads.length && [...j.heads].sort().join() === [...input.heads].sort().join();
  if (!same) return { ok: false, status: 409, error: "the live versions changed since the review agent read them: ask again" };
  const note = input.note?.trim() || null;
  if (!input.agree && !note) return { ok: false, status: 409, error: "overruling the review agent says why" };
  const passed = input.agree ? j.passed : !j.passed;
  await db
    .update(gateJudgements)
    .set({ confirmedBy: input.by, confirmedPassed: passed, confirmNote: note, confirmedAt: new Date() })
    .where(eq(gateJudgements.id, j.id));
  return { ok: true, passed };
}
