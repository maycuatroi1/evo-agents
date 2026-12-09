import { and, count, eq } from "drizzle-orm";
import type { Db } from "../../db/client";
import {
  bannedTerms,
  assets,
  campaigns,
  creativeSteps,
  deliverableVersions,
  leadershipStandards,
  members,
  reviewHistory,
  spaceMembers,
  spaces,
} from "../../db/schema";
import { AGENTS } from "../design/agents";
import type { KgClient } from "./client";
import { typedOf, type indexDeclared } from "./explore";
import { rightsState } from "../assets/rights";
import { seedHref, threadSeed } from "./seed";
import { slugOfNode, type Kind } from "./typed";

// The node detail panel: what the hub says of a node as the reader (kg_node: locked or not, its links) and, for a
// node the reader may read, the workspace's own attributes of the row it renders and the thread it belongs to.

export interface Attr {
  key: string;
  value: string;
}

export interface NodeLink {
  rel: string;
  dir: "out" | "in";
  id: string;
  kind: Kind;
  name: string;
}

export interface NodeDetail {
  id: string;
  kind: Kind;
  name: string;
  locked: boolean;
  level: string | null;
  space: string | null;
  attrs: Attr[];
  links: NodeLink[];
  /** The campaign thread the node belongs to, when it has one. */
  thread: string | null;
  /** Where a new thread that starts from this node opens; null for a locked node. */
  useIn: string | null;
}

type Index = ReturnType<typeof indexDeclared>;

const EXCERPT = 280;
const cut = (s: string) => (s.length <= EXCERPT ? s : `${s.slice(0, EXCERPT - 1).trimEnd()}…`);

export async function nodeDetail(db: Db, client: KgClient, index: Index, id: string): Promise<NodeDetail | null> {
  const typed = typedOf(id, index);
  if (!typed) return null;
  const d = index.get(slugOfNode(typed)!)!;
  const got = await client.node(typed);
  const base = { id: typed, kind: d.kindName, space: d.space, level: got.node.label?.level ?? null };
  if (got.node.locked) return { ...base, name: "", locked: true, attrs: [], links: [], thread: null, useIn: null };

  const links: NodeLink[] = [];
  for (const [dir, list] of [["out", got.out], ["in", got.in]] as const) {
    for (const l of list) {
      const other = typedOf(l.node, index);
      if (!other || other === typed || l.rel === "defines") continue;
      const od = index.get(slugOfNode(other)!)!;
      if (links.some((x) => x.id === other && x.rel === l.rel && x.dir === dir)) continue;
      links.push({ rel: l.rel, dir, id: other, kind: od.kindName, name: l.name ?? od.slug });
    }
  }
  const { attrs, thread } = await attributes(db, d.kindName, d.entityId, d.spaceId);
  const name = got.node.name ?? d.slug;
  const seed = threadSeed({ kind: d.kindName, name, locked: false, attrs });
  return { ...base, name, locked: false, attrs, links, thread, useIn: seed ? seedHref(seed) : null };
}

async function attributes(db: Db, kind: Kind, entityId: string, spaceId: string | null): Promise<{ attrs: Attr[]; thread: string | null }> {
  const attrs: Attr[] = [];
  let thread: string | null = null;
  const put = (key: string, value: unknown) => {
    if (value !== null && value !== undefined && value !== "") attrs.push({ key, value: String(value) });
  };
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  switch (kind) {
    case "Campaign": {
      if (!uuid.test(entityId)) break;
      const [c] = await db
        .select({ sop: campaigns.sop, status: campaigns.status, createdAt: campaigns.createdAt, by: members.displayName })
        .from(campaigns)
        .innerJoin(members, eq(members.id, campaigns.createdBy))
        .where(eq(campaigns.id, entityId));
      if (!c) break;
      put("sop", c.sop);
      put("status", c.status);
      put("createdBy", c.by);
      put("createdAt", c.createdAt.toISOString().slice(0, 10));
      thread = `/create/${entityId}`;
      break;
    }
    case "Insight": {
      if (!uuid.test(entityId)) break;
      const [s] = await db
        .select({ payload: creativeSteps.payload })
        .from(creativeSteps)
        .where(and(eq(creativeSteps.campaignId, entityId), eq(creativeSteps.step, "empathy")));
      if (typeof s?.payload.notes === "string") put("notes", cut(s.payload.notes));
      thread = `/create/${entityId}`;
      break;
    }
    case "Brief":
    case "Angle": {
      if (!uuid.test(entityId)) break;
      const [s] = await db
        .select({ payload: creativeSteps.payload })
        .from(creativeSteps)
        .where(and(eq(creativeSteps.campaignId, entityId), eq(creativeSteps.step, kind === "Brief" ? "context" : "angle")));
      if (typeof s?.payload.notes === "string") put("notes", cut(s.payload.notes));
      thread = `/create/${entityId}`;
      break;
    }
    case "Asset": {
      if (!uuid.test(entityId)) break;
      const [a] = await db
        .select({ licence: assets.licence, expiresAt: assets.rightsExpiresAt, channels: assets.channels, regions: assets.regions })
        .from(assets)
        .where(eq(assets.id, entityId));
      if (!a) break;
      put("rights", rightsState({ licence: a.licence, expiresAt: a.expiresAt, channels: a.channels, regions: a.regions }));
      put("licence", a.licence);
      put("channels", a.channels.join(", "));
      put("regions", a.regions.join(", "));
      break;
    }
    case "Research": {
      // Read only when the reader passed the hub's check above; the panel still keeps the notes short.
      if (!uuid.test(entityId)) break;
      const [s] = await db
        .select({ payload: creativeSteps.payload })
        .from(creativeSteps)
        .where(and(eq(creativeSteps.campaignId, entityId), eq(creativeSteps.step, "research")));
      if (typeof s?.payload.notes === "string") put("notes", cut(s.payload.notes));
      thread = `/create/${entityId}`;
      break;
    }
    case "Artifact": {
      if (!uuid.test(entityId)) break;
      const [v] = await db
        .select({ campaignId: deliverableVersions.campaignId, version: deliverableVersions.version, format: deliverableVersions.format, note: deliverableVersions.note, by: members.displayName })
        .from(deliverableVersions)
        .innerJoin(members, eq(members.id, deliverableVersions.createdBy))
        .where(eq(deliverableVersions.id, entityId));
      if (!v) break;
      put("format", v.format.toUpperCase());
      put("version", v.version);
      put("createdBy", v.by);
      put("note", v.note ? cut(v.note) : null);
      thread = `/create/${v.campaignId}`;
      break;
    }
    case "Approval": {
      if (!uuid.test(entityId)) break;
      const [a] = await db
        .select({ campaignId: reviewHistory.campaignId, round: reviewHistory.round, tier: reviewHistory.tier, decision: reviewHistory.decision, note: reviewHistory.note, by: members.displayName })
        .from(reviewHistory)
        .innerJoin(members, eq(members.id, reviewHistory.actorId))
        .where(eq(reviewHistory.id, entityId));
      if (!a) break;
      put("tier", a.tier);
      put("decision", a.decision);
      put("round", a.round);
      put("signedBy", a.by);
      put("note", a.note ? cut(a.note) : null);
      thread = `/create/${a.campaignId}`;
      break;
    }
    case "BrainRule": {
      if (!spaceId) break;
      const banned = /^[^:]+:banned:(.+)$/.exec(entityId);
      if (banned) {
        const [b] = await db.select({ reason: bannedTerms.reason }).from(bannedTerms).where(and(eq(bannedTerms.spaceId, spaceId), eq(bannedTerms.term, banned[1]!)));
        put("term", banned[1]);
        put("reason", b?.reason);
        break;
      }
      const standard = /^[^:]+:standard:(.+)$/.exec(entityId);
      if (standard) {
        const [s] = await db
          .select({ label: leadershipStandards.label, kind: leadershipStandards.kind, value: leadershipStandards.value })
          .from(leadershipStandards)
          .where(and(eq(leadershipStandards.spaceId, spaceId), eq(leadershipStandards.code, standard[1]!)));
        put("code", standard[1]);
        put("standard", s?.label);
        put("value", s?.value);
      }
      break;
    }
    case "Agent": {
      const a = AGENTS.find((x) => entityId.endsWith(`:${x.id}`));
      put("handle", a ? `@${a.handle}` : null);
      break;
    }
    case "TeamMember":
      put("login", entityId);
      break;
    case "BrandSpace": {
      if (!uuid.test(entityId)) break;
      const [s] = await db.select({ slug: spaces.slug }).from(spaces).where(eq(spaces.id, entityId));
      const [m] = await db.select({ n: count() }).from(spaceMembers).where(eq(spaceMembers.spaceId, entityId));
      put("slug", s?.slug);
      put("members", m?.n);
      break;
    }
    case "Audience":
      break;
  }
  return { attrs, thread };
}
