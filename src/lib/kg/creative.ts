import { AGENTS } from "../design/agents";
import { rightsState, type Rights } from "../assets/rights";
import { scoreTotal, MAX_SCORE } from "../create/flow";
import { slugOf, slugPart, type CreativeDoc, type Level } from "./typed";

// What one brand space holds, rendered as the typed documents of the enterprise graph: the space, its campaigns
// with their insight, research and audience, the deliverable versions (artifacts), the sign-offs (approvals), the
// brain rules and the crew. Pure functions over rows the store reads, so a test can check every declaration.
//
// The hub's docs routes check a document's stored label alone, not the level and audience its block declares (only
// the graph reads those), so a document says what a node is in a few words and never carries a confidential text.

export interface SpaceRow {
  id: string;
  slug: string;
  name: string;
  /** The space's hub group chat; without one nothing of the space is written (fail closed). */
  chatId: number | null;
}

export interface CampaignRow {
  id: string;
  title: string;
  sop: string;
  status: string;
  createdBy: string;
  steps: { step: string; payload: Record<string, unknown> }[];
}

export interface VersionRow {
  id: string;
  campaignId: string;
  version: number;
  format: string;
  note: string | null;
  createdBy: string;
  reverted: boolean;
  assetId?: string | null;
}

export interface AssetRow extends Rights {
  id: string;
  name: string;
  contentType: string;
  origin: string;
}

export interface ApprovalRow {
  id: string;
  campaignId: string;
  round: number;
  tier: string;
  decision: string;
  actor: string;
}

export interface SpaceData {
  space: SpaceRow;
  campaigns: CampaignRow[];
  versions: VersionRow[];
  approvals: ApprovalRow[];
  assets?: AssetRow[];
  bannedTerms: { term: string; reason: string | null }[];
  standards: { code: string; label: string }[];
}

export interface MemberRow {
  login: string;
  displayName: string;
  /** The slugs of the spaces they are in. */
  spaces: string[];
}

const EXCERPT = 400;

export const spaceSlug = (space: string) => slugOf("space", space);
export const campaignSlug = (id: string) => slugOf("campaign", id);
export const insightSlug = (campaignId: string) => slugOf("insight", campaignId);
export const researchSlug = (campaignId: string) => slugOf("research", campaignId);
export const artifactSlug = (id: string) => slugOf("artifact", id);
export const briefSlug = (campaignId: string) => slugOf("brief", campaignId);
export const angleSlug = (campaignId: string) => slugOf("angle", campaignId);
export const assetSlug = (id: string) => slugOf("asset", id);
export const approvalSlug = (id: string) => slugOf("approval", id);
export const memberSlug = (login: string) => slugOf("member", login);
export const agentSlug = (space: string, agent: string) => slugOf("agent", space, agent);
export const audienceSlug = (space: string, name: string) => slugOf("audience", space, slugPart(name, 50));
export const bannedSlug = (space: string, term: string) => slugOf("rule", space, "banned", slugPart(term, 40));
export const standardSlug = (space: string, code: string) => slugOf("rule", space, slugPart(code, 40));

function excerpt(text: string, max = EXCERPT): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length <= max ? flat : `${flat.slice(0, max - 1).trimEnd()}…`;
}

function notes(c: CampaignRow, step: string): string {
  const payload = c.steps.find((s) => s.step === step)?.payload ?? {};
  return typeof payload.notes === "string" ? payload.notes.trim() : "";
}

const AUDIENCE_LINE = /^\s*(?:audience|target audience|đối tượng(?: mục tiêu)?|khách hàng mục tiêu)\s*[:：]\s*(.+)$/im;

/** The audience a campaign's Context names: `payload.audience`, else a line "Audience: ..." of its notes. */
export function audienceOf(c: CampaignRow): string | null {
  const payload = c.steps.find((s) => s.step === "context")?.payload ?? {};
  const named = typeof payload.audience === "string" ? payload.audience : AUDIENCE_LINE.exec(notes(c, "context"))?.[1];
  const name = named?.replace(/\s+/g, " ").trim().slice(0, 120);
  return name ? name : null;
}

/** Research is confidential unless its step says otherwise; everything else is internal unless it says so. */
function levelOf(c: CampaignRow, step: string, fallback: Level): Level {
  const payload = c.steps.find((s) => s.step === step)?.payload ?? {};
  if (payload.confidential === true) return "confidential";
  if (payload.confidential === false) return "internal";
  return fallback;
}

/** The typed documents of one brand space; none when it has no hub chat to give them an audience. */
export function spaceDocs(data: SpaceData): CreativeDoc[] {
  const { space } = data;
  if (!space.chatId) return [];
  const audience = [`chat:${space.chatId}`];
  const base = { audience, spaceId: space.id };
  const home = spaceSlug(space.slug);
  const docs: CreativeDoc[] = [
    {
      ...base,
      slug: home,
      kind: "BrandSpace",
      title: space.name,
      text: `Brand space ${space.name} (${space.slug}) of the creative workspace.`,
      links: {},
      level: "internal",
      entityId: space.id,
    },
  ];

  const crew = Object.fromEntries(AGENTS.map((a) => [a.id, agentSlug(space.slug, a.id)]));
  for (const a of AGENTS) {
    docs.push({
      ...base,
      slug: crew[a.id]!,
      kind: "Agent",
      title: `${a.name}, ${space.name}`,
      text: `@${a.handle} of the crew of ${space.name}.`,
      links: { in_space: [home] },
      level: "internal",
      entityId: `${space.id}:${a.id}`,
    });
  }

  for (const b of data.bannedTerms) {
    docs.push({
      ...base,
      slug: bannedSlug(space.slug, b.term),
      kind: "BrainRule",
      title: `Banned: ${b.term}`,
      text: b.reason ? `Layer 2 banned term. ${excerpt(b.reason)}` : "Layer 2 banned term.",
      links: { in_space: [home], enforced_by: [crew.brand!, crew.compliance!] },
      level: "internal",
      entityId: `${space.id}:banned:${b.term}`,
    });
  }
  for (const s of data.standards) {
    docs.push({
      ...base,
      slug: standardSlug(space.slug, s.code),
      kind: "BrainRule",
      title: `Layer 5: ${s.label}`,
      text: `Leadership standard ${s.code}.`,
      links: { in_space: [home], enforced_by: [crew.brand!] },
      level: "internal",
      entityId: `${space.id}:standard:${s.code}`,
    });
  }

  const audiences = new Map<string, string>();
  for (const c of data.campaigns) {
    const slug = campaignSlug(c.id);
    const links: CreativeDoc["links"] = { in_space: [home], created_by: [memberSlug(c.createdBy)] };
    const angle = scoreTotal(c.steps.find((s) => s.step === "angle")?.payload.scores as Record<string, unknown> | undefined);
    const insight = notes(c, "empathy");
    const research = notes(c, "research");
    const audience = audienceOf(c);
    if (insight) {
      links.uses = [insightSlug(c.id)];
      docs.push({
        ...base,
        slug: insightSlug(c.id),
        kind: "Insight",
        title: `Insight: ${c.title}`,
        text: excerpt(insight),
        links: { in_space: [home], ...(research ? { derived_from: [researchSlug(c.id)] } : {}) },
        level: levelOf(c, "empathy", "internal"),
        entityId: c.id,
      });
    }
    if (research) {
      const level = levelOf(c, "research", "confidential");
      docs.push({
        ...base,
        slug: researchSlug(c.id),
        kind: "Research",
        title: `Research: ${c.title}`,
        text: level === "confidential" ? "Research notes of the campaign; the text stays in the workspace." : excerpt(research),
        links: { in_space: [home] },
        level,
        entityId: c.id,
      });
    }
    const brief = notes(c, "context");
    if (brief) {
      links.uses = [...(links.uses ?? []), briefSlug(c.id)];
      const level = levelOf(c, "context", "internal");
      docs.push({
        ...base,
        slug: briefSlug(c.id),
        kind: "Brief",
        title: `Brief: ${c.title}`,
        text: level === "confidential" ? "Brief of the campaign; the text stays in the workspace." : excerpt(brief),
        links: { in_space: [home], brief_of: [slug] },
        level,
        entityId: c.id,
      });
    }
    const angleNotes = notes(c, "angle");
    if (angle !== null || angleNotes) {
      docs.push({
        ...base,
        slug: angleSlug(c.id),
        kind: "Angle",
        title: `Angle: ${c.title}`,
        text: [angle !== null ? `Scored ${angle} of ${MAX_SCORE}.` : "", angleNotes ? excerpt(angleNotes) : ""].filter(Boolean).join(" "),
        links: { in_space: [home], angle_of: [slug], ...(insight ? { derived_from: [insightSlug(c.id)] } : {}) },
        level: levelOf(c, "angle", "internal"),
        entityId: c.id,
      });
    }
    if (audience) {
      const aSlug = audienceSlug(space.slug, audience);
      links.targets = [aSlug];
      if (!audiences.has(aSlug)) audiences.set(aSlug, audience);
    }
    const facts = [`SOP: ${c.sop}.`, `Status: ${c.status}.`];
    if (angle !== null) facts.push(`Angle: ${angle} of ${MAX_SCORE}.`);
    docs.push({ ...base, slug, kind: "Campaign", title: c.title, text: facts.join(" "), links, level: "internal", entityId: c.id });
  }
  for (const [slug, name] of audiences) {
    docs.push({
      ...base,
      slug,
      kind: "Audience",
      title: name,
      text: `Audience of campaigns in ${space.name}.`,
      links: { in_space: [home] },
      level: "internal",
      entityId: `${space.id}:audience:${slug}`,
    });
  }

  const libraryAssets = new Set<string>();
  for (const a of data.assets ?? []) {
    libraryAssets.add(a.id);
    const state = rightsState(a);
    const rights =
      state === "none"
        ? "No usage rights recorded."
        : `Rights ${state}: ${a.licence}, ${a.expiresAt ? `until ${new Date(a.expiresAt).toISOString().slice(0, 10)}` : "perpetual"}, channels ${a.channels.join(" ")}, regions ${a.regions.join(" ")}.`;
    docs.push({
      ...base,
      slug: assetSlug(a.id),
      kind: "Asset",
      title: a.name,
      text: `Library asset (${a.contentType}, ${a.origin}). ${rights}`,
      links: { in_space: [home] },
      level: "internal",
      entityId: a.id,
    });
  }

  const known = new Set(data.campaigns.map((c) => c.id));
  const angled = new Set(docs.filter((d) => d.kind === "Angle").map((d) => d.entityId));
  for (const v of data.versions) {
    if (v.reverted || !known.has(v.campaignId)) continue;
    const title = data.campaigns.find((c) => c.id === v.campaignId)!.title;
    docs.push({
      ...base,
      slug: artifactSlug(v.id),
      kind: "Artifact",
      title: `${v.format.toUpperCase()} v${v.version}, ${title}`,
      text: v.note ? excerpt(v.note, 200) : `Version ${v.version} of the ${v.format} format.`,
      links: {
        artifact_of: [campaignSlug(v.campaignId)],
        made_by: [memberSlug(v.createdBy)],
        ...(angled.has(v.campaignId) ? { built_on: [angleSlug(v.campaignId)] } : {}),
        ...(v.assetId && libraryAssets.has(v.assetId) ? { uses: [assetSlug(v.assetId)] } : {}),
      },
      level: "internal",
      entityId: v.id,
    });
  }
  for (const a of data.approvals) {
    if (!known.has(a.campaignId)) continue;
    const title = data.campaigns.find((c) => c.id === a.campaignId)!.title;
    docs.push({
      ...base,
      slug: approvalSlug(a.id),
      kind: "Approval",
      title: `${a.tier} ${a.decision === "approved" ? "approved" : "asked for changes"}, ${title}, round ${a.round}`,
      text: `Sign-off by ${a.actor} as ${a.tier}: ${a.decision}.`,
      links: { approves: [campaignSlug(a.campaignId)], signed_by: [memberSlug(a.actor)] },
      level: "internal",
      entityId: a.id,
    });
  }
  return docs;
}

/** A team member of the enterprise: one document with no audience, linked to the spaces they are in. */
export function memberDoc(m: MemberRow): CreativeDoc {
  return {
    slug: memberSlug(m.login),
    kind: "TeamMember",
    title: m.displayName || m.login,
    text: `Team member ${m.login}.`,
    links: { in_space: m.spaces.map(spaceSlug) },
    level: "internal",
    audience: [],
    spaceId: null,
    entityId: m.login,
  };
}
