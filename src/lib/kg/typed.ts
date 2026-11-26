import { createHash } from "node:crypto";

// The typed documents the workspace writes into the enterprise's hub project, in the format the hub's docs feature
// reads (evo-agents `evo_agents/hub/server/docs/typed.py`, docs/kg.md "Typed documents"): a YAML block at the top of
// the Markdown declares the node kind, the links to other documents by slug, the level and the audience. At the next
// build the document's node `defines` a typed node `plugin.docs:<kind in lower case>:<slug>`.
//
// Every brand space of an enterprise shares one hub project, so the graph is one; what keeps a space's nodes to its
// members is the audience: `chat:<id>` of the space's hub group chat, whose members are kept equal to the space's
// (src/lib/kg/audience.ts). A level the project's ladder lacks reads as its highest on the hub, so `confidential`
// is locked for everyone below the top of a ladder without that name.

export { SOURCE, KINDS, RELATIONS, LEVELS, nodeId, documentId, slugOfNode, kindOfNode } from "./kinds";
export type { Kind, Relation, Level } from "./kinds";
import { type Kind, type Level, type Relation } from "./kinds";

export const SLUG = /^[a-z0-9][a-z0-9-]{0,99}$/;
const CHAT = /^chat:[1-9][0-9]*$/;

/** One document the workspace keeps in the graph: what it renders and what it declares. */
export interface CreativeDoc {
  slug: string;
  kind: Kind;
  title: string;
  /** Markdown below the block: a short description, never the whole of a confidential text. */
  text: string;
  links: Partial<Record<Relation, string[]>>;
  level: Level;
  /** `chat:<id>` of the brand space; empty only for a document of the whole enterprise. */
  audience: string[];
  /** The space it belongs to (null: the whole enterprise) and the app row it renders. */
  spaceId: string | null;
  entityId: string;
}

/** A slug part from free text: lower case ASCII, digits and hyphens, at most `max` characters. */
export function slugPart(text: string, max = 40): string {
  const out = text
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/đ/gi, "d")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, max)
    .replace(/-+$/, "");
  return out || "x";
}

/** A slug of the given parts, short enough for the hub; a too long one keeps its start and a hash of the whole. */
export function slugOf(...parts: string[]): string {
  const whole = parts.map((p) => slugPart(p, 60)).join("-");
  if (whole.length <= 100) return whole;
  const hash = createHash("sha256").update(whole).digest("hex").slice(0, 12);
  return `${whole.slice(0, 87).replace(/-+$/, "")}-${hash}`;
}

/** A YAML scalar the hub reads back as the same string: plain when it is a slug, a level or a kind. */
function scalar(value: string): string {
  if (/^[A-Za-z0-9][A-Za-z0-9:_-]*$/.test(value)) return value;
  return JSON.stringify(value);
}

/** The Markdown of a document: the YAML block the hub reads, the title as heading, then the text. */
export function renderDoc(doc: CreativeDoc): string {
  for (const a of doc.audience) if (!CHAT.test(a)) throw new Error(`audience ${a} is not chat:<id>`);
  const lines = ["---", `type: ${doc.kind}`];
  const links = Object.entries(doc.links)
    .map(([rel, slugs]) => [rel, [...new Set((slugs ?? []).filter((s) => SLUG.test(s)))].sort()] as const)
    .filter(([, slugs]) => slugs.length > 0)
    .sort(([a], [b]) => a.localeCompare(b));
  if (links.length) {
    lines.push("links:");
    for (const [rel, slugs] of links) lines.push(`  ${rel}: ${slugs.length === 1 ? slugs[0] : `[${slugs.join(", ")}]`}`);
  }
  lines.push(`level: ${doc.level}`);
  const audience = [...new Set(doc.audience)].sort();
  if (audience.length === 1) lines.push(`audience: ${scalar(audience[0]!)}`);
  else if (audience.length > 1) lines.push(`audience: [${audience.map(scalar).join(", ")}]`);
  lines.push("---", "", `# ${doc.title.replace(/\s+/g, " ").trim()}`, "");
  const text = doc.text.trim();
  return lines.join("\n") + (text ? `${text}\n` : "");
}

/** What a sync compares: the rendered document and its title. */
export function docHash(doc: CreativeDoc): string {
  return createHash("sha256").update(`${doc.title}\n${renderDoc(doc)}`).digest("hex");
}

/** The declared links of a document as target slugs, one entry per (relation, slug). */
export function declaredLinks(links: Partial<Record<string, string[]>>): { rel: string; slug: string }[] {
  return Object.entries(links).flatMap(([rel, slugs]) => (slugs ?? []).map((slug) => ({ rel, slug })));
}
