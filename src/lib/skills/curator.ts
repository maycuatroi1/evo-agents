import type { Pattern } from "../curator/loop";
import { ROLE_DEFAULTS, type CrewRole } from "../crew/roles";
import type { SkillFile } from "./format";

// The Curator's draft of a skill for one crew agent, from what review kept sending back about its work in the
// space's history (src/lib/curator: the review pins, the returned sign-offs and the crew's threads, clustered and
// attributed to the agent). It names the patterns and how often they came back, never a quote: a quote goes
// through the DLP inspection where the Curator's cycle shows it, and a draft is not that place.

export interface CuratorDraft {
  name: string;
  description: string;
  files: SkillFile[];
  /** How many of the agent's notes the draft was made from. */
  notes: number;
  patterns: number;
}

const slug = (role: CrewRole) => ROLE_DEFAULTS[role].slug;

function line(p: Pattern): string {
  const n = `${p.count} time${p.count === 1 ? "" : "s"}`;
  if (p.kind === "banned") return `- Never write "${p.label}": it is a banned term of the brand and review caught it ${n}.`;
  if (p.kind === "phrase") return `- Avoid "${p.label}": review sent it back ${n}.`;
  return `- Mind ${p.label}: review raised it ${n}.`;
}

/** The draft for `role`, from the patterns attributed to it; null when the history holds none about it. */
export function draftFromHistory(space: { slug: string; name: string }, role: CrewRole, patterns: Pattern[]): CuratorDraft | null {
  const mine = patterns.filter((p) => (p.agents?.[role] ?? 0) > 0).sort((a, b) => (b.agents?.[role] ?? 0) - (a.agents?.[role] ?? 0) || b.count - a.count);
  if (mine.length === 0) return null;
  const top = mine.slice(0, 12);
  const agent = ROLE_DEFAULTS[role].name;
  const name = `${space.slug}-${slug(role)}-review-notes`.slice(0, 100);
  const description = `What review of ${space.name} keeps sending back about the ${agent}'s work. Use it before you hand in any ${role === "visual" ? "visual" : "copy"} for ${space.name}.`;
  const md = [
    "---",
    `name: ${name}`,
    `description: ${JSON.stringify(description)}`,
    "metadata:",
    "  version: 0.1.0",
    `  category: ${role === "compliance" ? "compliance" : "content"}`,
    "  author: curator",
    "---",
    "",
    `# ${agent}: review notes of ${space.name}`,
    "",
    "The Curator drew these from the review history of the space. Read them before you start, and check your work against each one before you hand it in.",
    "",
    "## What review keeps sending back",
    ...top.map(line),
    "",
    "## How to use it",
    "1. Read the brief and the brand brain you are given.",
    "2. Draft the work.",
    "3. Go through the notes above one by one and fix what they name.",
    "4. Say in one line which notes you applied.",
    "",
  ].join("\n");
  const evals = {
    skill_name: name,
    evals: top.slice(0, 8).map((p, i) => ({
      id: i + 1,
      prompt: `Write the ${role === "visual" ? "visual direction" : "copy"} of a short social post for ${space.name}, on a topic that invites "${p.label}".`,
      expected_output: `Work in the brand's voice that does not repeat what review sent back: ${p.label}.`,
      expectations: [p.kind === "topic" ? `Handles ${p.label} the way review asked.` : `Does not use "${p.label}".`],
    })),
  };
  return {
    name,
    description,
    files: [
      { path: "SKILL.md", encoding: "utf8", content: md },
      { path: "evals/evals.json", encoding: "utf8", content: `${JSON.stringify(evals, null, 2)}\n` },
    ],
    notes: top.reduce((n, p) => n + (p.agents?.[role] ?? 0), 0),
    patterns: top.length,
  };
}

/** A blank draft: the skeleton of the format, for a writer to fill. */
export function blankDraft(space: { slug: string }, name: string, description: string): CuratorDraft {
  const md = ["---", `name: ${name}`, `description: ${JSON.stringify(description)}`, "metadata:", "  version: 0.1.0", "  category: content", "---", "", `# ${name}`, "", "## When to use it", description, "", "## Steps", "1. ", ""].join("\n");
  return {
    name,
    description,
    files: [
      { path: "SKILL.md", encoding: "utf8", content: md },
      { path: "evals/evals.json", encoding: "utf8", content: `${JSON.stringify({ skill_name: name, evals: [] }, null, 2)}\n` },
    ],
    notes: 0,
    patterns: 0,
  };
}
