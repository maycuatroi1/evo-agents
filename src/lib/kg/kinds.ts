import type { MessageKey } from "../i18n";

// The node kinds and relations of the workspace's typed documents and the ids the hub's build gives their nodes.
// Free of server modules, so the Graph screen's client code reads it too.

export const SOURCE = "plugin.docs";

export const KINDS = [
  "BrandSpace",
  "Campaign",
  "Artifact",
  "Insight",
  "Audience",
  "BrainRule",
  "Approval",
  "TeamMember",
  "Agent",
  "Research",
  "Brief",
  "Angle",
  "Asset",
] as const;
export type Kind = (typeof KINDS)[number];

export const RELATIONS = [
  "in_space",
  "targets",
  "uses",
  "derived_from",
  "created_by",
  "artifact_of",
  "made_by",
  "approves",
  "signed_by",
  "enforced_by",
  "brief_of",
  "angle_of",
  "built_on",
] as const;
export type Relation = (typeof RELATIONS)[number];

export const LEVELS = ["internal", "confidential"] as const;
export type Level = (typeof LEVELS)[number];

/** The id of a document's typed node, as the hub's build names it. */
export function nodeId(kind: Kind, slug: string): string {
  return `${SOURCE}:${kind.toLowerCase()}:${slug}`;
}

/** The id of a document's own node. */
export function documentId(slug: string): string {
  return `${SOURCE}:document:${slug}`;
}

/** The slug a node id of the docs feature names: its typed node, its document or a section of it; null otherwise. */
export function slugOfNode(id: string): string | null {
  const m = /^plugin\.docs:([a-z]+):([a-z0-9][a-z0-9-]{0,99})(#.*)?$/.exec(id);
  return m ? m[2]! : null;
}

export function kindOfNode(id: string): Kind | null {
  const m = /^plugin\.docs:([a-z]+):/.exec(id);
  return (m && KINDS.find((k) => k.toLowerCase() === m[1])) || null;
}

export const KIND_KEYS: Record<Kind, { one: MessageKey; many: MessageKey }> = {
  BrandSpace: { one: "graph.kind.brandSpace", many: "graph.kinds.brandSpace" },
  Campaign: { one: "graph.kind.campaign", many: "graph.kinds.campaign" },
  Artifact: { one: "graph.kind.artifact", many: "graph.kinds.artifact" },
  Insight: { one: "graph.kind.insight", many: "graph.kinds.insight" },
  Audience: { one: "graph.kind.audience", many: "graph.kinds.audience" },
  BrainRule: { one: "graph.kind.brainRule", many: "graph.kinds.brainRule" },
  Approval: { one: "graph.kind.approval", many: "graph.kinds.approval" },
  TeamMember: { one: "graph.kind.teamMember", many: "graph.kinds.teamMember" },
  Agent: { one: "graph.kind.agent", many: "graph.kinds.agent" },
  Research: { one: "graph.kind.research", many: "graph.kinds.research" },
  Brief: { one: "graph.kind.brief", many: "graph.kinds.brief" },
  Angle: { one: "graph.kind.angle", many: "graph.kinds.angle" },
  Asset: { one: "graph.kind.asset", many: "graph.kinds.asset" },
};

