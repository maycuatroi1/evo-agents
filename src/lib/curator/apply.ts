import { fold } from "../brain/check";
import type { Brain } from "../brain/document";
import type { PopTemplate } from "../pop/library";
import { nextPopVersion } from "../pop/library";
import type { Applied, Proposal } from "./loop";

export const LEADERSHIP_LAYER = 5;

/** The block of review lines an approval appends to layer 5, or null when it has none. */
export function leadershipBlock(proposal: Proposal, day: string): string | null {
  const lines = proposal.leadershipLines.map((l) => `- ${l.replace(/^#+\s*/, "")}`);
  return lines.length ? `Curator, ${day}:\n${lines.join("\n")}` : null;
}

/** The banned terms the update adds to `brain`, as the brain writes them: those it does not hold yet. */
export function addedTerms(brain: Brain, proposal: Proposal): string[] {
  return brainWithUpdate(brain, proposal, "").banned.slice(brain.banned.length).map((b) => b.term);
}

/** The brain with the approved update: the new banned terms it does not hold yet, and the review lines appended to
 * layer 5 under the cycle's date. A term the brain format cannot carry (a backtick) is left out. */
export function brainWithUpdate(brain: Brain, proposal: Proposal, day: string): Brain {
  const known = new Set(brain.banned.map((b) => fold(b.term)));
  const added = proposal.addBanned.filter((b) => !b.term.includes("`") && !known.has(fold(b.term)) && known.add(fold(b.term)));
  const block = leadershipBlock(proposal, day);
  const has5 = brain.layers.some((l) => l.layer === LEADERSHIP_LAYER);
  const layers = has5 ? brain.layers : [...brain.layers, { layer: LEADERSHIP_LAYER, title: "Leadership standards", body: "" }];
  return {
    ...brain,
    banned: [...brain.banned, ...added.map((b) => ({ term: b.term.replace(/[\r\n]+/g, " "), reason: b.reason }))],
    layers: layers.map((l) =>
      l.layer === LEADERSHIP_LAYER && block ? { ...l, body: [l.body.trimEnd(), block].filter(Boolean).join("\n\n") } : l,
    ),
  };
}

/** The next version of each template the update names, built on its latest version (which may be newer than the
 * one the proposal saw) with the appendix after its prompt detail. */
export function templateUpdates(all: PopTemplate[], proposal: Proposal) {
  return proposal.prompts.flatMap((p) => {
    const versions = all.filter((t) => t.slug === p.slug);
    if (versions.length === 0) return [];
    const latest = versions.reduce((a, b) => (b.version > a.version ? b : a));
    return [
      {
        slug: latest.slug,
        version: nextPopVersion(all, latest.slug),
        sop: latest.sop,
        teamSlug: latest.teamSlug,
        purpose: latest.purpose,
        organizationContext: latest.organizationContext,
        promptDetail: `${latest.promptDetail.trimEnd()}\n\n${p.appendix}`,
      },
    ];
  });
}

/** The brain without what an approval wrote: the terms it added and the block it appended to layer 5. What was
 * edited since stays: a term or a block that changed is no longer the approval's to take back. */
export function brainWithout(brain: Brain, applied: Applied): Brain {
  const added = new Set(applied.banned.map(fold));
  const block = applied.block;
  return {
    ...brain,
    banned: brain.banned.filter((b) => !added.has(fold(b.term))),
    layers: brain.layers.map((l) => {
      if (l.layer !== LEADERSHIP_LAYER || !block) return l;
      const at = l.body.lastIndexOf(block);
      if (at < 0) return l;
      return { ...l, body: (l.body.slice(0, at) + l.body.slice(at + block.length)).replace(/\n{3,}/g, "\n\n").trim() };
    }),
  };
}

/** The next version of each template an approval wrote, back to the version before it. A template edited since the
 * approval (its latest version is not the approval's) keeps the edit: the undo names it as left. */
export function templateReverts(all: PopTemplate[], applied: Applied) {
  const back: ReturnType<typeof templateUpdates> = [];
  const left: string[] = [];
  for (const t of applied.templates) {
    const versions = all.filter((v) => v.slug === t.slug);
    const latest = versions.reduce<PopTemplate | null>((a, b) => (!a || b.version > a.version ? b : a), null);
    const before = versions.find((v) => v.version === t.fromVersion);
    if (!latest || !before || latest.version !== t.version) {
      left.push(t.slug);
      continue;
    }
    back.push({
      slug: before.slug,
      version: nextPopVersion(all, before.slug),
      sop: before.sop,
      teamSlug: before.teamSlug,
      purpose: before.purpose,
      organizationContext: before.organizationContext,
      promptDetail: before.promptDetail,
    });
  }
  return { back, left };
}

/** An agent's instructions with the approved lines after them, once. */
export function instructionsWith(instructions: string, lines: string[]): string {
  const add = lines.filter((l) => !instructions.includes(l));
  if (!add.length) return instructions;
  return [instructions.trimEnd(), `Curator:\n${add.map((l) => `- ${l}`).join("\n")}`].filter(Boolean).join("\n\n");
}
