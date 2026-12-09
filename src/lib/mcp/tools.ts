import { rightsState, type Rights } from "../assets/rights";
import { checkBrain, fold, type BannedTerm, type Standard } from "../brain/check";
import type { Inspection } from "../dlp-kinds";
import type { KgNode } from "../kg/client";
import { exclusionOf } from "../knowledge/lifecycle";
import { composePop, searchLibrary, type PopTemplate } from "../pop/library";
import { checkVersion, type BrandRule } from "../rules/model";
import { LINK_TTL_SECONDS, WORKSPACE_LEVEL, levelAllowed, type McpLevel, type McpTool } from "./model";

// The four tools an assistant reaches the organization's knowledge with. Each reads as the connected person: their
// brand spaces only, the graph through their own hub session (the hub applies their clearance), and every piece of
// data passes the admin's maximum level on top. What the graph labels customer or secret, or labels in a way this
// app does not know, never leaves. Text read from the graph or the template library also goes through the hub
// project's DLP policy when there is one.

export interface McpSpace {
  id: string;
  slug: string;
  name: string;
  hubProject: string | null;
}

export interface McpAsset extends Rights {
  id: string;
  spaceId: string;
  name: string;
  contentType: string;
  objectKey: string;
  tags: string[];
}

/** What the tools read, scoped to one connection's person. */
export interface ToolBackend {
  spaces(): Promise<McpSpace[]>;
  /** The graph of `project` with the person's own hub session; null when there is no session to read it with. */
  graph(project: string): Promise<{ search(query: string, limit: number): Promise<KgNode[]>; inspect(text: string): Promise<Inspection> } | null>;
  brain(space: McpSpace): Promise<{ banned: BannedTerm[]; standards: Standard[] }>;
  rules(spaceId: string): Promise<BrandRule[]>;
  assets(spaceIds: string[]): Promise<McpAsset[]>;
  link(objectKey: string, seconds: number): Promise<string>;
  templates(spaceId: string): Promise<PopTemplate[]>;
}

export interface ToolOutcome {
  text: string;
  structured: Record<string, unknown>;
  isError: boolean;
  result: "ok" | "warn" | "bad";
  /** For the audit row: the space read, and how much was held back. */
  detail: Record<string, unknown>;
}

const fail = (text: string, detail: Record<string, unknown> = {}): ToolOutcome => ({ text, structured: { error: text }, isError: true, result: "bad", detail });

const str = (v: unknown, max: number) => (typeof v === "string" ? v.trim().slice(0, max) : "");
const limitOf = (v: unknown, dflt: number) => (typeof v === "number" && Number.isInteger(v) ? Math.min(20, Math.max(1, v)) : dflt);

async function spacesFor(backend: ToolBackend, wanted: string): Promise<McpSpace[] | string> {
  const mine = await backend.spaces();
  if (!wanted) return mine.length ? mine : "You are not a member of any brand space.";
  const one = mine.find((s) => s.slug === wanted);
  return one ? [one] : `No brand space "${wanted}" among yours.`;
}

const SNIPPET_KEYS = ["summary", "text", "excerpt", "description", "body", "content"];
const SOURCE_KEYS = ["uri", "url", "path", "source"];

function firstString(props: Record<string, unknown> | undefined, keys: string[], max: number): string | null {
  for (const k of keys) {
    const v = props?.[k];
    if (typeof v === "string" && v.trim()) return v.trim().slice(0, max);
  }
  return null;
}

/** Text that leaves through the graph's project: what the DLP policy gives back, or null when it blocks or cannot say. */
async function screened(graph: { inspect(text: string): Promise<Inspection> }, text: string): Promise<string | null> {
  try {
    const i = await graph.inspect(text);
    return i.blocked ? null : i.text;
  } catch {
    return null;
  }
}

async function askKnowledge(args: Record<string, unknown>, backend: ToolBackend, max: McpLevel): Promise<ToolOutcome> {
  const question = str(args.question, 500);
  if (!question) return fail("Ask a question.");
  const scoped = await spacesFor(backend, str(args.space, 60));
  if (typeof scoped === "string") return fail(scoped);
  const projects = [...new Set(scoped.map((s) => s.hubProject).filter((p): p is string => !!p))];
  if (!projects.length) return fail("None of these brand spaces has a knowledge graph yet.");
  const sources: Record<string, unknown>[] = [];
  let withheld = 0;
  let unread = 0;
  for (const project of projects.slice(0, 3)) {
    const graph = await backend.graph(project);
    if (!graph) {
      unread++;
      continue;
    }
    for (const n of await graph.search(question, 12)) {
      if (n.locked || !levelAllowed(n.label?.level, max)) {
        withheld++;
        continue;
      }
      const raw = [n.name ?? n.id, firstString(n.props, SNIPPET_KEYS, 1200)].filter(Boolean).join("\n");
      const text = await screened(graph, raw);
      if (text === null) {
        withheld++;
        continue;
      }
      sources.push({ id: n.id, kind: n.kind, title: n.name ?? n.id, level: n.label!.level, excerpt: text, source: firstString(n.props, SOURCE_KEYS, 500), project });
    }
  }
  if (unread === projects.length) return fail("Your hub session could not be opened: sign in to the workspace again, then retry.");
  const lines = sources.map((s, i) => `[${i + 1}] ${s.title} (${s.kind}, ${s.id})${s.source ? ` ${s.source}` : ""}\n${s.excerpt}`);
  const note = withheld ? `\n\n${withheld} result(s) were held back: their data level is not open to assistants.` : "";
  return {
    text: sources.length ? `Sources for "${question}":\n\n${lines.join("\n\n")}${note}` : `Nothing in the knowledge base answers "${question}".${note}`,
    structured: { question, sources, withheld },
    isError: false,
    result: withheld ? "warn" : "ok",
    detail: { spaces: scoped.map((s) => s.slug), returned: sources.length, withheld },
  };
}

async function checkContent(args: Record<string, unknown>, backend: ToolBackend, max: McpLevel): Promise<ToolOutcome> {
  const text = str(args.text, 20000);
  if (!text) return fail("Give the text to check.");
  if (!levelAllowed(WORKSPACE_LEVEL, max)) return fail("The brand brain is internal and this server is open to public data only.");
  const scoped = await spacesFor(backend, str(args.space, 60));
  if (typeof scoped === "string") return fail(scoped);
  if (scoped.length > 1) return fail(`Name the brand space to check against: ${scoped.map((s) => s.slug).join(", ")}.`);
  const space = scoped[0]!;
  const brain = checkBrain(text, await backend.brain(space));
  const rules = (await backend.rules(space.id))
    .map((r) => ({ rule: r, ...checkVersion(r, { id: "mcp", format: "all", body: text, note: null }) }))
    .filter((r) => r.outcome === "block" || r.outcome === "warn")
    .map((r) => ({ title: r.rule.title, outcome: r.outcome, detail: r.detail }));
  const passed = brain.passed && !rules.some((r) => r.outcome === "block");
  const lines = [
    passed ? `Passes the brand of ${space.name}.` : `Does not pass the brand of ${space.name}.`,
    ...brain.banned.map((b) => `- Banned term "${b.term}" x${b.count}${b.reason ? `: ${b.reason}` : ""}`),
    ...brain.standards.filter((s) => !s.passed).map((s) => `- ${s.code} ${s.label}: ${s.detail}`),
    ...rules.map((r) => `- Rule "${r.title}" (${r.outcome}): ${r.detail ?? ""}`),
  ];
  return {
    text: lines.join("\n"),
    structured: { space: space.slug, passed, banned: brain.banned, standards: brain.standards, rules },
    isError: false,
    result: passed ? "ok" : "warn",
    detail: { spaces: [space.slug], passed, findings: brain.banned.length + brain.standards.filter((s) => !s.passed).length + rules.length },
  };
}

async function findAssets(args: Record<string, unknown>, backend: ToolBackend, max: McpLevel, now: Date): Promise<ToolOutcome> {
  if (!levelAllowed(WORKSPACE_LEVEL, max)) return fail("The asset library is internal and this server is open to public data only.");
  const scoped = await spacesFor(backend, str(args.space, 60));
  if (typeof scoped === "string") return fail(scoped);
  const words = fold(str(args.query, 200)).split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  const channel = str(args.channel, 20);
  const slugOf = new Map(scoped.map((s) => [s.id, s.slug]));
  const found = (await backend.assets(scoped.map((s) => s.id)))
    .filter((a) => {
      const state = rightsState(a, now);
      if (state !== "ok" && state !== "soon") return false;
      if (channel && !a.channels.includes(channel)) return false;
      const hay = fold([a.name, ...a.tags].join(" "));
      return words.every((w) => hay.includes(w));
    })
    .slice(0, limitOf(args.limit, 10));
  const items = await Promise.all(
    found.map(async (a) => ({
      id: a.id,
      name: a.name,
      space: slugOf.get(a.spaceId) ?? null,
      contentType: a.contentType,
      tags: a.tags,
      channels: a.channels,
      licence: a.licence,
      rightsExpireAt: a.expiresAt ? new Date(a.expiresAt).toISOString() : null,
      url: await backend.link(a.objectKey, LINK_TTL_SECONDS),
      urlExpiresIn: LINK_TTL_SECONDS,
    })),
  );
  const lines = items.map((a) => `- ${a.name} (${a.contentType}, ${a.space}): ${a.url}`);
  return {
    text: items.length ? `${items.length} approved asset(s); the links expire in ${LINK_TTL_SECONDS / 60} minutes:\n${lines.join("\n")}` : "No approved asset matches.",
    structured: { assets: items },
    isError: false,
    result: "ok",
    detail: { spaces: scoped.map((s) => s.slug), returned: items.length },
  };
}

async function findTemplates(args: Record<string, unknown>, backend: ToolBackend, max: McpLevel, now: Date): Promise<ToolOutcome> {
  if (!levelAllowed(WORKSPACE_LEVEL, max)) return fail("The P.O.P library is internal and this server is open to public data only.");
  const scoped = await spacesFor(backend, str(args.space, 60));
  if (typeof scoped === "string") return fail(scoped);
  const limit = limitOf(args.limit, 5);
  const out: Record<string, unknown>[] = [];
  let withheld = 0;
  for (const space of scoped) {
    const live = (await backend.templates(space.id)).filter((t) => exclusionOf({ status: t.status ?? "draft", validFrom: t.validFrom ?? null, validUntil: t.validUntil ?? null }, now) === null);
    const graph = space.hubProject ? await backend.graph(space.hubProject) : null;
    for (const t of searchLibrary(live, { q: str(args.query, 200) }).items) {
      if (out.length >= limit) break;
      const prompt = graph ? await screened(graph, composePop(t)) : composePop(t);
      if (prompt === null) {
        withheld++;
        continue;
      }
      out.push({ slug: t.slug, version: t.version, space: space.slug, sop: t.sop, team: t.teamSlug, reuse: t.totalReuse, prompt });
    }
  }
  const lines = out.map((t) => `## ${t.slug} v${t.version} (${t.space}, reused ${t.reuse}x)\n${t.prompt}`);
  const note = withheld ? `\n\n${withheld} template(s) were held back by the data protection policy.` : "";
  return {
    text: out.length ? `${lines.join("\n\n")}${note}` : `No approved P.O.P template matches.${note}`,
    structured: { templates: out, withheld },
    isError: false,
    result: withheld ? "warn" : "ok",
    detail: { spaces: scoped.map((s) => s.slug), returned: out.length, withheld },
  };
}

export async function runTool(name: McpTool, args: Record<string, unknown>, backend: ToolBackend, max: McpLevel, now = new Date()): Promise<ToolOutcome> {
  try {
    switch (name) {
      case "ask_knowledge":
        return await askKnowledge(args, backend, max);
      case "check_content":
        return await checkContent(args, backend, max);
      case "find_assets":
        return await findAssets(args, backend, max, now);
      case "find_templates":
        return await findTemplates(args, backend, max, now);
    }
  } catch (e) {
    return fail("The tool failed; try again later.", { error: e instanceof Error ? e.message.slice(0, 200) : "error" });
  }
}
