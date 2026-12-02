import { checkBrain, fold, occurrences, type BannedTerm, type Standard } from "../brain/check";
import { ROLE_DEFAULTS, type CrewRole } from "../crew/roles";
import type { AnsweredBy } from "../model/answered";
import type { LibraryEntry } from "../pop/library";

// The Curator's four steps in a brand space: capture the review pins, the return reasons and the thread history of
// the crew (src/lib/curator/history.ts), group the ones that repeat, replay the proposed update on the hub against a
// test set of real returned deliverables, and let a Creative Director approve it into the brand brain, the P.O.P
// templates and the crew's agent instructions. A cycle moves through the steps in order and ends approved or
// rejected; a Creative Director may ask for another fix before deciding, and undo an approved cycle. What it changes
// is written only at the approval, and taken back only by the undo.

export const CURATOR_STEPS = [
  { key: "capture", label: "Capture", hint: "review pins and return reasons since the last approved cycle" },
  { key: "cluster", label: "Group repeats", hint: "the notes that come back, and the update they call for" },
  { key: "replay", label: "Replay", hint: "the hub runs the update against real returned work" },
  { key: "approve", label: "Approve", hint: "a manager writes the update into the brain and the templates" },
] as const;
export type CuratorStep = (typeof CURATOR_STEPS)[number]["key"];
export type CycleStatus = "open" | "approved" | "rejected" | "reverted";

export interface Signal {
  /** A review pin, a return reason of a sign-off, a person's message in a crew run, or what a run's checks found. */
  source: "pin" | "return" | "thread" | "run";
  id: string;
  campaignId: string;
  /** The version the note was made on, which joins the replay's test set. */
  versionId: string | null;
  text: string;
  /** The crew agent whose work the note is about, when the history tells. */
  agent?: CrewRole | null;
  /** The campaign's thread, where a quote of the note points. */
  threadId?: string | null;
  /** When it was made, in ms since the epoch. */
  at?: number | null;
}

/** A quote of the history as a finding shows it: the text the hub's DLP inspection gave back, or why there is none. */
export interface Quote {
  signalId: string;
  source: Signal["source"] | "hub";
  campaignId: string | null;
  threadId: string | null;
  agent: CrewRole | null;
  at: number | null;
  text: string | null;
  /** Why the text is not shown: the policy blocked it, the inspection failed, or the space has no hub project. */
  withheld: "blocked" | "unavailable" | "no_project" | null;
}

export interface Pattern {
  key: string;
  kind: "phrase" | "banned" | "topic";
  label: string;
  count: number;
  signalIds: string[];
  /** How many of its notes are about each crew agent. */
  agents?: Partial<Record<CrewRole, number>>;
  /** The threads its notes come from. */
  threads?: number;
  /** Up to QUOTES_PER_PATTERN quotes, after the DLP inspection. */
  quotes?: Quote[];
  /** Hits of its words in the hub project's history (runs and chats), when the hub was asked. */
  historyHits?: number | null;
}

/** The ways the Curator tries to fix what repeats; "try another fix" moves to the next one. */
export const STRATEGIES = ["brain", "agents", "templates"] as const;
export type Strategy = (typeof STRATEGIES)[number];

export interface AgentLine {
  role: CrewRole;
  line: string;
}

export interface Proposal {
  addBanned: { term: string; reason: string }[];
  leadershipLines: string[];
  prompts: { slug: string; fromVersion: number; appendix: string }[];
  /** Lines added to the instructions of the crew's agent profiles on the hub. */
  agents?: AgentLine[];
  strategy?: Strategy;
  /** Who grouped the notes it fixes: the Curator's model through the hub, or clusterSignals (./model.ts). */
  groupedBy?: AnsweredBy;
}

export interface Verdict {
  armA: number;
  armB: number;
  total: number;
  won: boolean;
}

/** What a capture read: the threads with history in the window, their messages, and the window. */
export interface ReadStats {
  threads: number;
  messages: number;
  from: string | null;
  to: string;
}

/** What an approval wrote, kept so the undo can take exactly that back. */
export interface Applied {
  day: string;
  /** The banned terms it added (as written into the brain) and the block it appended to layer 5. */
  banned: string[];
  block: string | null;
  templates: { slug: string; version: number; fromVersion: number }[];
  agents: { handle: string; before: string; after: string }[];
}

export type Replay =
  | { mode: "hub"; taskId: number; state: string; verdict: Verdict | null }
  | { mode: "sandbox"; state: "done"; verdict: Verdict };

export interface TestItem {
  versionId: string;
  text: string;
}

/** A cycle a week: the next one is due a week after the latest one started. */
export const CYCLE_DAYS = 7;
export const MIN_REPEAT = 2;
export const QUOTES_PER_PATTERN = 3;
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

/** The crew agents a pattern is most about, the most noted first. */
export function agentsOf(p: Pattern): CrewRole[] {
  return (Object.entries(p.agents ?? {}) as [CrewRole, number][])
    .filter(([, n]) => n > 0)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([r]) => r);
}

/** Step 2's update: new banned terms from the repeated phrases, lines for the leadership standard, an appendix for
 * the most reused templates and a line for the instructions of each agent a pattern is about. Another strategy
 * moves the fix: "agents" writes it into the agents' instructions and the templates, leaving the brain as it is;
 * "templates" only into the templates. */
export function proposeUpdate(patterns: Pattern[], templates: LibraryEntry[], topTemplates = 5, strategy: Strategy = "brain"): Proposal {
  const brain = strategy === "brain";
  const addBanned = brain
    ? patterns.filter((p) => p.kind === "phrase").map((p) => ({ term: p.label, reason: `returned ${p.count} times in review` }))
    : [];
  const leadershipLines = brain
    ? patterns.map((p) =>
        p.kind === "topic"
          ? `Reviewers raised "${p.label}" ${p.count} times: check it before sending for approval.`
          : `Reviewers returned "${p.label}" ${p.count} times: never use it.`,
      )
    : [];
  const avoid = patterns.map((p) => p.label).join("; ");
  const appendix =
    strategy === "templates"
      ? `Before you answer, check the draft for each of these and rewrite it if it is there: ${avoid}.`
      : `Reviewers keep returning: ${avoid}. Avoid each of them.`;
  const prompts = [...templates]
    .sort((a, b) => b.totalReuse - a.totalReuse || a.slug.localeCompare(b.slug))
    .slice(0, topTemplates)
    .map((t) => ({ slug: t.slug, fromVersion: t.version, appendix }));
  const agents: AgentLine[] = [];
  if (strategy !== "templates") {
    const byRole = new Map<CrewRole, string[]>();
    for (const p of patterns) for (const r of agentsOf(p).slice(0, 1)) byRole.set(r, [...(byRole.get(r) ?? []), p.label]);
    for (const [role, labels] of byRole) {
      agents.push({
        role,
        line:
          strategy === "agents"
            ? `Reviewers keep returning work that has: ${labels.join("; ")}. Check your output for each and rewrite it before you hand it on.`
            : `Reviewers returned work for: ${labels.join("; ")}. Avoid each of them.`,
      });
    }
  }
  return { addBanned, leadershipLines, prompts, agents, strategy };
}

/** The strategy after `current`, or null when every one was tried. */
export function nextStrategy(current: Strategy | undefined): Strategy | null {
  const i = STRATEGIES.indexOf(current ?? "brain");
  return STRATEGIES[i + 1] ?? null;
}

export interface DiffLine {
  op: "+" | "-" | " ";
  text: string;
}

export interface DiffBlock {
  target: "brain" | "pop" | "agent";
  /** What it changes, as the diff's header names it: brain / layer-2 / banned terms, pop / kv-headline / v3 to v4. */
  title: string;
  lines: DiffLine[];
}

/** The proposal as a diff of what it changes: the brain's banned terms and layer 5, each template's next version and
 * each agent's instructions. `current` is what the cycle reads now: the templates' latest versions and the agents'
 * hub handles. */
export function proposalDiff(
  proposal: Proposal,
  current: { space: string; templates: { slug: string; version: number; promptDetail: string }[]; handles: Partial<Record<CrewRole, string>>; day: string },
): DiffBlock[] {
  const out: DiffBlock[] = [];
  if (proposal.addBanned.length) {
    out.push({
      target: "brain",
      title: `brain / ${current.space} / layer-2 / banned terms`,
      lines: proposal.addBanned.map((b) => ({ op: "+", text: `"${b.term}"  (${b.reason})` })),
    });
  }
  if (proposal.leadershipLines.length) {
    out.push({
      target: "brain",
      title: `brain / ${current.space} / layer-5 / leadership standards`,
      lines: [{ op: "+", text: `Curator, ${current.day}:` }, ...proposal.leadershipLines.map((l): DiffLine => ({ op: "+", text: `- ${l}` }))],
    });
  }
  for (const p of proposal.prompts) {
    const latest = current.templates.filter((t) => t.slug === p.slug).sort((a, b) => b.version - a.version)[0];
    if (!latest) continue;
    const tail = latest.promptDetail.trimEnd().split("\n").slice(-2);
    out.push({
      target: "pop",
      title: `pop / ${p.slug} / v${latest.version} to v${latest.version + 1}`,
      lines: [...tail.map((t): DiffLine => ({ op: " ", text: t })), { op: "+", text: "" }, { op: "+", text: p.appendix }],
    });
  }
  for (const a of proposal.agents ?? []) {
    out.push({
      target: "agent",
      title: `agents / ${current.handles[a.role] ?? a.role} / instructions`,
      lines: [{ op: "+", text: a.line }],
    });
  }
  return out;
}

/** The agent's name for a line of a proposal. */
export const agentName = (role: CrewRole) => ROLE_DEFAULTS[role].name;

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
    `Proposed review lines: ${proposal.leadershipLines.join(" ") || "none"}`,
    `Proposed agent instructions: ${(proposal.agents ?? []).map((a) => `${agentName(a.role)}: ${a.line}`).join(" ") || "none"}`,
    `Proposed template appendix: ${proposal.prompts[0]?.appendix ?? "none"}`,
    "For each item, judge whether the current guidance (arm a) and the guidance with the update (arm b) would have",
    'caught the problem before review. End with one JSON line: {"arm_a": <caught by a>, "arm_b": <caught by b>, "total": <items>}.',
    "",
    items,
  ].join("\n");
}

export type CycleAction = "cluster" | "replay" | "approve" | "reject" | "revise" | "revert";

/** Why a cycle cannot take an action now, or null when it can. */
export function refusal(
  cycle: { step: CuratorStep; status: CycleStatus; replay: Replay | null; proposal?: Proposal | null; applied?: Applied | null },
  action: CycleAction,
): string | null {
  if (action === "revert") {
    if (cycle.status !== "approved") return cycle.status === "reverted" ? "already undone" : "only an approved cycle can be undone";
    return cycle.applied ? null : "this cycle was approved before undo was kept: nothing to take back";
  }
  if (cycle.status !== "open") return `this cycle is ${cycle.status}`;
  switch (action) {
    case "revise":
      if (cycle.step === "capture" || !cycle.proposal) return "group the repeats first";
      return nextStrategy(cycle.proposal.strategy) ? null : "every fix was tried: approve one or reject the cycle";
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
