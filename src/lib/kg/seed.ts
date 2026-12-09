import type { Kind } from "./kinds";

// What a graph node becomes in a new thread: the first words of its brief, so the person starts from the node and
// edits the rest. A locked node has no seed: its name and text are not the reader's to copy.

export const MAX_SEED = 1500;

const LEAD: Record<Kind, string> = {
  BrandSpace: "Work for the brand space",
  Campaign: "Build on the campaign",
  Artifact: "Build on the deliverable",
  Insight: "Start from the insight",
  Audience: "Write for the audience",
  BrainRule: "Respect the brand rule",
  Approval: "Follow up on the sign-off",
  TeamMember: "Work with",
  Agent: "Brief the agent",
  Research: "Start from the research",
  Brief: "Start from the brief",
  Angle: "Start from the angle",
  Asset: "Use the library asset",
};

export function threadSeed(node: { kind: Kind; name: string; locked: boolean; attrs: readonly { key: string; value: string }[] }): string | null {
  if (node.locked || !node.name.trim()) return null;
  const detail = node.attrs.find((a) => a.key === "notes" || a.key === "note");
  const lines = [`${LEAD[node.kind]} "${node.name.replace(/\s+/g, " ").trim()}".`];
  if (detail) lines.push(detail.value.replace(/\s+/g, " ").trim());
  return lines.join("\n").slice(0, MAX_SEED);
}

export function seedHref(seed: string): string {
  return `/create?${new URLSearchParams({ seed: seed.slice(0, MAX_SEED) })}`;
}

export function seedFrom(param: string | string[] | undefined): string {
  const v = Array.isArray(param) ? param[0] : param;
  return typeof v === "string" ? v.slice(0, MAX_SEED) : "";
}
