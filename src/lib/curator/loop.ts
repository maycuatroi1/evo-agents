import { checkBrain, fold, occurrences, type BannedTerm, type Standard } from "../brain/check";
import type { LibraryEntry } from "../pop/library";

// The Curator's four steps in a brand space: capture the review pins and return reasons, group the ones that repeat,
// replay the proposed update on the hub against a test set of real returned deliverables, and let a manager approve
// it into the brand brain and the P.O.P templates. A cycle moves through the steps in order and ends approved or
// rejected; what it changes is written only at the approval.

export const CURATOR_STEPS = [
  { key: "capture", label: "Capture", hint: "review pins and return reasons since the last approved cycle" },
  { key: "cluster", label: "Group repeats", hint: "the notes that come back, and the update they call for" },
  { key: "replay", label: "Replay", hint: "the hub runs the update against real returned work" },
  { key: "approve", label: "Approve", hint: "a manager writes the update into the brain and the templates" },
] as const;
export type CuratorStep = (typeof CURATOR_STEPS)[number]["key"];
export type CycleStatus = "open" | "approved" | "rejected";

export interface Signal {
  source: "pin" | "return";
  id: string;
  campaignId: string;
  /** The version the note was made on, which joins the replay's test set. */
  versionId: string | null;
  text: string;
}

export interface Pattern {
  key: string;
  kind: "phrase" | "banned" | "topic";
  label: string;
  count: number;
  signalIds: string[];
}

export interface Proposal {
  addBanned: { term: string; reason: string }[];
  leadershipLines: string[];
  prompts: { slug: string; fromVersion: number; appendix: string }[];
}

export interface Verdict {
  armA: number;
  armB: number;
  total: number;
  won: boolean;
}

export type Replay =
  | { mode: "hub"; taskId: number; state: string; verdict: Verdict | null }
  | { mode: "sandbox"; state: "done"; verdict: Verdict };

export interface TestItem {
  versionId: string;
  text: string;
}

export const MIN_REPEAT = 2;
const STOP = new Set(
  "this that with from have here there they them their what when where which while would could should about above after again also because been before being below between both into more most only other over same some such than then these those through under very your please make just like need needs".split(
    " ",
  ),
);

/** Quoted phrases of a note: "..." or “...”, 2 to 60 characters. */
export function quoted(text: string): string[] {
  return [...text.matchAll(/["“]([^"”]{2,60})["”]/g)].map((m) => fold(m[1]!.trim())).filter(Boolean);
}

function topics(text: string): string[] {
  return [...new Set(fold(text).split(/[^\p{L}\p{N}]+/u).filter((w) => w.length >= 4 && !STOP.has(w)))];
}

/** Step 2: the notes that repeat. A phrase quoted in several notes is a candidate banned term; a note naming a
 * banned term is a breach the brain already knows; the rest group by the word they share most. */
export function clusterSignals(signals: Signal[], banned: BannedTerm[], minRepeat = MIN_REPEAT): Pattern[] {
  const groups = new Map<string, Pattern>();
  const add = (key: string, kind: Pattern["kind"], label: string, s: Signal) => {
    const g = groups.get(key) ?? { key, kind, label, count: 0, signalIds: [] };
    if (!g.signalIds.includes(s.id)) {
      g.signalIds.push(s.id);
      g.count += 1;
    }
    groups.set(key, g);
  };
  const rest: Signal[] = [];
  for (const s of signals) {
    const breach = banned.find((b) => occurrences(s.text, b.term) > 0);
    const phrases = quoted(s.text).filter((p) => !banned.some((b) => fold(b.term) === p));
    if (breach) add(`banned:${fold(breach.term)}`, "banned", breach.term, s);
    for (const p of phrases) add(`phrase:${p}`, "phrase", p, s);
    if (!breach && phrases.length === 0) rest.push(s);
  }
  const df = new Map<string, number>();
  for (const s of rest) for (const w of topics(s.text)) df.set(w, (df.get(w) ?? 0) + 1);
  for (const s of rest) {
    const best = topics(s.text)
      .filter((w) => (df.get(w) ?? 0) >= minRepeat)
      .sort((a, b) => df.get(b)! - df.get(a)! || a.localeCompare(b))[0];
    if (best) add(`topic:${best}`, "topic", best, s);
  }
  return [...groups.values()]
    .filter((g) => g.count >= minRepeat)
    .sort((a, b) => b.count - a.count || a.key.localeCompare(b.key));
}

/** Step 2's update: new banned terms from the repeated phrases, lines for the leadership standard, and an appendix
 * for the most reused templates. */
export function proposeUpdate(patterns: Pattern[], templates: LibraryEntry[], topTemplates = 5): Proposal {
  const addBanned = patterns
    .filter((p) => p.kind === "phrase")
    .map((p) => ({ term: p.label, reason: `returned ${p.count} times in review` }));
  const leadershipLines = patterns.map((p) =>
    p.kind === "topic"
      ? `Reviewers raised "${p.label}" ${p.count} times: check it before sending for approval.`
      : `Reviewers returned "${p.label}" ${p.count} times: never use it.`,
  );
  const avoid = patterns.map((p) => p.label).join("; ");
  const prompts = [...templates]
    .sort((a, b) => b.totalReuse - a.totalReuse || a.slug.localeCompare(b.slug))
    .slice(0, topTemplates)
    .map((t) => ({ slug: t.slug, fromVersion: t.version, appendix: `Reviewers keep returning: ${avoid}. Avoid each of them.` }));
  return { addBanned, leadershipLines, prompts };
}

/** The deterministic replay of a workspace with no hub to run it: how many of the returned deliverables the brain
 * flags now (arm a) and with the update (arm b). */
export function sandboxReplay(testSet: TestItem[], brain: { banned: BannedTerm[]; standards: Standard[] }, proposal: Proposal): Verdict {
  const candidate = { banned: [...brain.banned, ...proposal.addBanned], standards: brain.standards };
  const armA = testSet.filter((t) => !checkBrain(t.text, brain).passed).length;
  const armB = testSet.filter((t) => !checkBrain(t.text, candidate).passed).length;
  return { armA, armB, total: testSet.length, won: armB > armA };
}

/** The verdict a hub replay's agent reports as its last JSON object {"arm_a": n, "arm_b": n, "total": n}. */
export function parseVerdict(output: string | null | undefined): Verdict | null {
  const found = [...(output ?? "").matchAll(/\{[^{}]*"arm_a"[^{}]*\}/g)].at(-1);
  if (!found) return null;
  try {
    const v = JSON.parse(found[0]) as { arm_a?: unknown; arm_b?: unknown; total?: unknown };
    if (![v.arm_a, v.arm_b, v.total].every((n) => Number.isInteger(n) && (n as number) >= 0)) return null;
    const [a, b, t] = [v.arm_a, v.arm_b, v.total] as number[];
    return { armA: a!, armB: b!, total: t!, won: b! > a! };
  } catch {
    return null;
  }
}

/** The task a hub replay runs. Only ids and the deliverables' text leave, after the DLP inspection. */
export function replayTask(patterns: Pattern[], proposal: Proposal, testSet: TestItem[]): string {
  const items = testSet.map((t, i) => `### Item ${i + 1} (${t.versionId})\n${t.text}`).join("\n\n");
  return [
    "Replay a proposed update of a brand's guidance against deliverables reviewers returned.",
    `Patterns: ${patterns.map((p) => `${p.label} (${p.count})`).join("; ")}.`,
    `Proposed banned terms: ${proposal.addBanned.map((b) => b.term).join("; ") || "none"}.`,
    `Proposed review lines: ${proposal.leadershipLines.join(" ")}`,
    "For each item, judge whether the current guidance (arm a) and the guidance with the update (arm b) would have",
    'caught the problem before review. End with one JSON line: {"arm_a": <caught by a>, "arm_b": <caught by b>, "total": <items>}.',
    "",
    items,
  ].join("\n");
}

export type CycleAction = "cluster" | "replay" | "approve" | "reject";

/** Why a cycle cannot take an action now, or null when it can. */
export function refusal(cycle: { step: CuratorStep; status: CycleStatus; replay: Replay | null }, action: CycleAction): string | null {
  if (cycle.status !== "open") return `this cycle is ${cycle.status}`;
  switch (action) {
    case "reject":
      return null;
    case "cluster":
      return cycle.step === "capture" ? null : "already grouped";
    case "replay":
      return cycle.step === "cluster" ? null : cycle.step === "capture" ? "group the repeats first" : "already replayed";
    case "approve":
      if (cycle.step !== "replay" || !cycle.replay) return "replay the update first";
      return cycle.replay.verdict ? null : "the replay has not reported yet";
  }
}
