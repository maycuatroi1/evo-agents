import type { RawFile } from "./archive";

// The Agent Skills format as the crew takes it: a folder whose SKILL.md opens with a YAML front matter (name,
// description, metadata.version, and optionally metadata.category and allowed-tools), then the instructions, with
// references/ and assets/ beside it and evals/evals.json for the cases the skill says it passes. This reads the
// subset of YAML those fields use; anything it does not know it keeps as text and never runs.

/** A skill name the hub takes (evo_agents.hub.skills): it is also the name the crew's skill axis allows. */
export const SKILL_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
export const RESERVED_NAMES = ["synced", "learned"];
export const CATEGORIES = ["strategy", "content", "paid", "gtm", "compliance", "other"] as const;
export type Category = (typeof CATEGORIES)[number];

/** Names the hub leaves out of a bundle, so they never reach a review either. */
const SKIPPED = new Set(["__pycache__", ".learned", ".DS_Store", ".skillfish.json", ".evo-hub.json", ".git"]);

/** The files of a skill the crew reads as text: not its evals (an answering agent would see what is expected of it),
 * not its assets, not its licence. Only these go into a task and the hub bundle (evals left out), and Compliance
 * blocks a link or an offer it cannot clean only in these. */
export const readByCrew = (path: string) => !/^(evals|assets)\//.test(path) && !/^(LICEN[CS]E|COPYING|NOTICE)(\.[A-Za-z]+)?$/i.test(path);
export const isEvalFile = (path: string) => path.startsWith("evals/");

/** A file of a skill as the workspace keeps it: text as it is, anything else (an image of assets/) in base64. */
export interface SkillFile {
  path: string;
  encoding: "utf8" | "base64";
  content: string;
  /** An execute bit was set in the package: Compliance blocks it, the hub would keep it. */
  executable?: boolean;
}

export interface Manifest {
  name: string;
  description: string;
  version: string | null;
  category: Category;
  allowedTools: string[];
}

export interface EvalCase {
  id: string;
  prompt: string;
  expected: string;
  expectations: string[];
  /** Where the case comes from: the skill's evals.json, or the workspace (its banned terms and claim rules). */
  origin: "skill" | "workspace";
}

const isText = (b: Buffer) => !b.includes(0) && Buffer.from(b.toString("utf8"), "utf8").equals(b);

/** The files of a package as a skill keeps them: the hub's skipped names left out, text decoded. */
export function toSkillFiles(raw: RawFile[]): SkillFile[] {
  return raw
    .filter((f) => !f.path.split("/").some((p) => SKIPPED.has(p)) && !f.path.endsWith(".pyc"))
    .map((f) => ({
      path: f.path,
      ...(isText(f.data) ? { encoding: "utf8" as const, content: f.data.toString("utf8") } : { encoding: "base64" as const, content: f.data.toString("base64") }),
      ...(f.executable ? { executable: true } : {}),
    }))
    .sort((a, b) => (a.path < b.path ? -1 : 1));
}

export const fileBytes = (f: SkillFile) => Buffer.from(f.content, f.encoding);

/** The folders of a package that hold a SKILL.md, at most three levels down: "" is the package's top. */
export function findSkillDirs(files: { path: string }[]): string[] {
  return files
    .filter((f) => f.path === "SKILL.md" || f.path.endsWith("/SKILL.md"))
    .map((f) => f.path.slice(0, -"SKILL.md".length).replace(/\/$/, ""))
    .filter((d) => (d ? d.split("/").length : 0) <= 3)
    .sort();
}

function scalar(raw: string): string {
  const v = raw.trim();
  if (v.length >= 2 && v.startsWith('"') && v.endsWith('"')) {
    try {
      return JSON.parse(v) as string;
    } catch {
      return v.slice(1, -1);
    }
  }
  if (v.length >= 2 && v.startsWith("'") && v.endsWith("'")) return v.slice(1, -1).replace(/''/g, "'");
  return v.replace(/\s+#.*$/, "");
}

type Yaml = Record<string, string | string[] | Record<string, string | string[]>>;

/** The front matter of a SKILL.md and its body: keys, one level of nested keys, inline or dashed lists, and the
 * folded and literal blocks a long description takes. */
export function parseFrontMatter(md: string): { meta: Yaml; body: string } | null {
  const m = /^\uFEFF?---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/.exec(md);
  if (!m) return null;
  const meta: Yaml = {};
  const lines = m[1]!.split(/\r?\n/);
  let parent: string | null = null;
  let listKey: { obj: Record<string, unknown>; key: string } | null = null;
  let block: { obj: Record<string, unknown>; key: string; indent: number; fold: boolean; parts: string[] } | null = null;
  const endBlock = () => {
    if (block) block.obj[block.key] = (block.fold ? block.parts.join(" ") : block.parts.join("\n")).trim();
    block = null;
  };
  for (const line of lines) {
    const indent = line.length - line.trimStart().length;
    if (block && (line.trim() === "" || indent >= block.indent)) {
      block.parts.push(line.trim());
      continue;
    }
    endBlock();
    if (!line.trim() || line.trimStart().startsWith("#")) continue;
    const dash = /^\s*-\s+(.*)$/.exec(line);
    if (dash && listKey) {
      const cur = listKey.obj[listKey.key];
      listKey.obj[listKey.key] = [...(Array.isArray(cur) ? cur : []), scalar(dash[1]!)];
      continue;
    }
    const kv = /^(\s*)([A-Za-z0-9_.-]+):\s*(.*)$/.exec(line);
    if (!kv) continue;
    const nested = kv[1]!.length > 0 && parent !== null;
    if (!nested) parent = null;
    const obj = (nested ? meta[parent!] : meta) as Record<string, unknown>;
    const key = kv[2]!;
    const value = kv[3]!;
    listKey = null;
    if (value === "") {
      if (!nested) {
        parent = key;
        meta[key] = {};
      }
      listKey = { obj: nested ? obj : meta, key };
      continue;
    }
    if (/^[>|][-+]?$/.test(value)) {
      block = { obj, key, indent: indent + 1, fold: value.startsWith(">"), parts: [] };
      continue;
    }
    if (value.startsWith("[") && value.endsWith("]")) {
      obj[key] = value.slice(1, -1).split(",").map(scalar).filter(Boolean);
      continue;
    }
    obj[key] = scalar(value);
  }
  endBlock();
  // A key whose value turned out to be a list is no longer the nested object it was opened as.
  for (const [k, v] of Object.entries(meta)) if (v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 0) delete meta[k];
  return { meta, body: m[2]! };
}

const str = (v: unknown) => (typeof v === "string" ? v.trim() : "");
const list = (v: unknown) => (Array.isArray(v) ? v.map(String) : typeof v === "string" && v.trim() ? v.trim().split(/[\s,]+/) : []);

/** The manifest of a skill's files, or what keeps it from being one. */
export function readManifest(files: SkillFile[]): { manifest: Manifest; problems: string[] } {
  const problems: string[] = [];
  const skill = files.find((f) => f.path === "SKILL.md");
  const fm = skill && skill.encoding === "utf8" ? parseFrontMatter(skill.content) : null;
  if (!skill) problems.push("there is no SKILL.md at the top of the skill");
  else if (!fm) problems.push("SKILL.md does not open with a front matter between --- lines");
  const meta = fm?.meta ?? {};
  const nested = (meta.metadata && typeof meta.metadata === "object" && !Array.isArray(meta.metadata) ? meta.metadata : {}) as Record<string, unknown>;
  const name = str(meta.name);
  const description = str(meta.description);
  if (fm && !name) problems.push("the front matter names no skill");
  else if (fm && (!SKILL_NAME.test(name) || RESERVED_NAMES.includes(name.toLowerCase()))) problems.push(`"${name}" is not a skill name the hub takes`);
  if (fm && !description) problems.push("the front matter has no description: the crew would not know when to use it");
  else if (description.length > 4096) problems.push("the description is over 4096 characters");
  const category = str(nested.category ?? meta.category).toLowerCase();
  return {
    manifest: {
      name,
      description,
      version: str(nested.version ?? meta.version) || null,
      category: (CATEGORIES as readonly string[]).includes(category) ? (category as Category) : "other",
      allowedTools: list(meta["allowed-tools"] ?? meta.allowed_tools),
    },
    problems,
  };
}

/** The cases of evals/evals.json: `{evals: [{id, prompt, expected_output, expectations}]}` or a bare list. */
export function readEvals(files: SkillFile[]): { cases: EvalCase[]; problem: string | null } {
  const f = files.find((x) => x.path === "evals/evals.json");
  if (!f) return { cases: [], problem: null };
  let data: unknown;
  try {
    data = JSON.parse(f.content);
  } catch {
    return { cases: [], problem: "evals/evals.json is not JSON" };
  }
  const items = Array.isArray(data) ? data : data && typeof data === "object" && Array.isArray((data as { evals?: unknown }).evals) ? (data as { evals: unknown[] }).evals : null;
  if (!items) return { cases: [], problem: "evals/evals.json holds no list of evals" };
  const cases = items.flatMap((x, i): EvalCase[] => {
    if (!x || typeof x !== "object") return [];
    const o = x as Record<string, unknown>;
    const prompt = str(o.prompt);
    if (!prompt) return [];
    return [
      {
        id: str(o.id) || String(o.id ?? i + 1),
        prompt: prompt.slice(0, 4000),
        expected: str(o.expected_output ?? o.expected).slice(0, 4000),
        expectations: list(o.expectations ?? o.assertions).slice(0, 20).map((e) => e.slice(0, 500)),
        origin: "skill",
      },
    ];
  });
  return { cases: cases.slice(0, 50), problem: null };
}
