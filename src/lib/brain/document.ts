import { createHash } from "node:crypto";
import { z } from "zod";
import { STANDARD_KINDS, StandardSchema, type BannedTerm, type Standard, type StandardKind } from "./check";

// A brand space's brain as one Markdown document on the hub (the hub's docs feature), which the hub's knowledge
// graph reads as a Document with a Section per heading: so the brain is searchable in the graph, editable on the hub,
// and parsed back here. Render and parse are inverses: parse(render(b)) equals b.

export interface Layer {
  layer: number;
  title: string;
  body: string;
}

export interface Brain {
  name: string;
  layers: Layer[];
  banned: BannedTerm[];
  standards: Standard[];
}

const LAYER_HEAD = /^## Layer ([1-5]): (.+)$/;
const BANNED_HEAD = "## Banned terms";
const STANDARDS_HEAD = "## Leadership standards";

/** A layer body may not hold a line the document uses as a heading of its own. */
export function headingClash(body: string): boolean {
  return body.split("\n").some((l) => /^#{1,2} /.test(l));
}

const noTick = (s: string) => !s.includes("`");

/** A brain as an admin saves it: the five layers once each, terms and standards that the document can carry. */
export const BrainInput = z.object({
  layers: z
    .array(
      z.object({
        layer: z.number().int().min(1).max(5),
        title: z.string().trim().min(1).max(120).refine((t) => !t.includes("\n")),
        body: z.string().trim().min(1).max(20_000).refine((b) => !headingClash(b), "a layer may not hold a # or ## heading"),
      }),
    )
    .length(5)
    .refine((ls) => new Set(ls.map((l) => l.layer)).size === 5, "the five layers, once each"),
  banned: z
    .array(z.object({ term: z.string().trim().min(1).max(120).refine(noTick), reason: z.string().trim().max(300).optional() }))
    .max(2000)
    .refine((bs) => new Set(bs.map((b) => b.term.toLowerCase())).size === bs.length, "a term is listed once"),
  standards: z
    .array(StandardSchema.refine((s) => noTick(s.value) && !s.label.includes("\n")))
    .max(200)
    .refine((ss) => new Set(ss.map((s) => s.code)).size === ss.length, "a standard code is listed once"),
});

export function docSlug(space: string): string {
  return `brand-brain-${space}`;
}

export function renderBrain(b: Brain): string {
  const out = [`# Brand brain: ${b.name}`, ""];
  for (const l of [...b.layers].sort((x, y) => x.layer - y.layer)) {
    out.push(`## Layer ${l.layer}: ${l.title}`, "", l.body.trim(), "");
  }
  out.push(BANNED_HEAD, "");
  for (const t of [...b.banned].sort((x, y) => x.term.localeCompare(y.term))) {
    out.push(t.reason ? `- \`${t.term}\`: ${t.reason}` : `- \`${t.term}\``);
  }
  out.push("", STANDARDS_HEAD, "");
  for (const s of [...b.standards].sort((x, y) => x.code.localeCompare(y.code))) {
    out.push(`- \`${s.code}\` ${s.kind} \`${s.value}\`: ${s.label}`);
  }
  return out.join("\n").trimEnd() + "\n";
}

export class BrainParseError extends Error {}

/** The brain a document holds; throws BrainParseError on a document that is not one. */
export function parseBrain(md: string): Brain {
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  const title = lines.findIndex((l) => l.startsWith("# Brand brain: "));
  if (title < 0) throw new BrainParseError("no '# Brand brain:' title");
  const name = lines[title]!.slice("# Brand brain: ".length).trim();
  const layers: Layer[] = [];
  const banned: BannedTerm[] = [];
  const standards: Standard[] = [];
  let section: "layer" | "banned" | "standards" | null = null;
  let current: Layer | null = null;
  const flush = () => {
    if (current) layers.push({ ...current, body: current.body.trim() });
    current = null;
  };
  for (const line of lines.slice(title + 1)) {
    const head = LAYER_HEAD.exec(line);
    if (head) {
      flush();
      section = "layer";
      current = { layer: Number(head[1]), title: head[2]!.trim(), body: "" };
      continue;
    }
    if (line === BANNED_HEAD || line === STANDARDS_HEAD) {
      flush();
      section = line === BANNED_HEAD ? "banned" : "standards";
      continue;
    }
    if (section === "layer" && current) {
      (current as Layer).body += line + "\n";
    } else if (section === "banned" && line.trim()) {
      const m = /^- `([^`]+)`(?:: (.+))?$/.exec(line);
      if (!m) throw new BrainParseError(`not a banned term line: ${line.slice(0, 80)}`);
      banned.push(m[2] ? { term: m[1]!, reason: m[2].trim() } : { term: m[1]! });
    } else if (section === "standards" && line.trim()) {
      const m = /^- `([^`]+)` (\w+) `([^`]+)`: (.+)$/.exec(line);
      if (!m || !(STANDARD_KINDS as readonly string[]).includes(m[2]!)) {
        throw new BrainParseError(`not a standard line: ${line.slice(0, 80)}`);
      }
      const s = StandardSchema.safeParse({ code: m[1], kind: m[2] as StandardKind, value: m[3], label: m[4] });
      if (!s.success) throw new BrainParseError(`bad standard ${m[1]}`);
      standards.push(s.data);
    }
  }
  flush();
  const seen = new Set(layers.map((l) => l.layer));
  if (layers.length !== 5 || seen.size !== 5) throw new BrainParseError("the five layers must be there, once each");
  return { name, layers: layers.sort((x, y) => x.layer - y.layer), banned, standards };
}

export function brainHash(b: Brain): string {
  return createHash("sha256").update(renderBrain(b)).digest("hex");
}

export type SyncAction = "none" | "push" | "pull" | "conflict";

export interface SyncState {
  /** Hash of the brain as last pushed or pulled; null before the first sync. */
  syncedHash: string | null;
  /** The hub document's version at the last sync; null before the first. */
  syncedVersion: number | null;
}

/** What a two-way sync does, from what changed on each side since the last one. Equal sides need nothing but the
 * state written down; both sides changed is a conflict, which the person resolves by naming the side that wins. */
export function planSync(state: SyncState, localHash: string, remote: { version: number; hash: string } | null): SyncAction {
  if (!remote) return "push";
  if (remote.hash === localHash) return "none";
  const localChanged = localHash !== state.syncedHash;
  const remoteChanged = remote.version !== state.syncedVersion;
  if (localChanged && remoteChanged) return "conflict";
  return remoteChanged ? "pull" : "push";
}
