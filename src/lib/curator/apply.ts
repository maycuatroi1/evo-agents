import { fold } from "../brain/check";
import type { Brain } from "../brain/document";
import type { PopTemplate } from "../pop/library";
import { nextPopVersion } from "../pop/library";
import type { Proposal } from "./loop";

export const LEADERSHIP_LAYER = 5;

/** The brain with the approved update: the new banned terms it does not hold yet, and the review lines appended to
 * layer 5 under the cycle's date. A term the brain format cannot carry (a backtick) is left out. */
export function brainWithUpdate(brain: Brain, proposal: Proposal, day: string): Brain {
  const known = new Set(brain.banned.map((b) => fold(b.term)));
  const added = proposal.addBanned.filter((b) => !b.term.includes("`") && !known.has(fold(b.term)) && known.add(fold(b.term)));
  const lines = proposal.leadershipLines.map((l) => `- ${l.replace(/^#+\s*/, "")}`);
  const block = lines.length ? `Curator, ${day}:\n${lines.join("\n")}` : "";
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
