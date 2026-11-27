import type { BannedTerm } from "../brain/check";
import { readByCrew, readManifest, type SkillFile } from "./format";

// Compliance's review of a skill before anything of it reaches the crew. A skill here is instructions and reference
// files and nothing else: a script, an executable, a binary outside assets/, a tool it asks for, an outbound call it
// tells the agent to make, or a request for a credential blocks it. Links out and offers are stripped from the text,
// and the bank's baseline, the brain's banned terms and the active brand locks are added as files the skill reads.
// The review is pure: the same files and workspace give the same findings, and they are stored with the version.

export type FindingKind = "pass" | "changed" | "added" | "blocked";

export interface Finding {
  kind: FindingKind;
  code: "scripts" | "binary" | "tools" | "outbound" | "credentials" | "links" | "offers" | "rules" | "context";
  title: string;
  detail: string;
  paths: string[];
}

export interface ComplianceResult {
  findings: Finding[];
  blocked: boolean;
  /** The files as the crew gets them: cleaned, with the workspace's rules and context added. */
  files: SkillFile[];
}

/** What a review adds of the workspace: the brain's banned words and two layers, and the active brand locks. */
export interface WorkspaceContext {
  space: string;
  /** The hub doc of the space's brand brain (`brand-brain-<space>`). */
  brainDoc: string;
  banned: BannedTerm[];
  layers: { layer: number; title: string; body: string }[];
  locks: { title: string; subtype: string; text: string; onViolation: string }[];
}

export const BANK_BASELINE = [
  "State the conditions of every rate, fee and reward next to it: the period, the minimum and who it is for.",
  "Never promise a return, an approval or a result: credit, savings and investment outcomes depend on the customer.",
  "No pressure on time or scarcity the offer does not have in writing.",
  "No comparison with a named competitor without a dated public source.",
  "Never ask for or repeat a customer's account number, card number, PIN, OTP or password, and never write one in an example.",
  "Leave out personal data: use a placeholder for every name, phone number and address.",
  "Anything about deposits, loans, cards or insurance carries the disclosure Compliance gives for the product.",
];

const SCRIPT_EXT = /\.(sh|bash|zsh|fish|py|pyw|js|mjs|cjs|ts|tsx|jsx|rb|pl|php|ps1|psm1|bat|cmd|com|exe|bin|so|dylib|dll|jar|class|wasm|lua|go|rs|c|cc|cpp|swift|kt|scpt|applescript|vbs|msi|apk|app|deb|rpm|out)$/i;
const ASSET_BINARY = /\.(png|jpe?g|gif|webp|avif|ico|pdf|woff2?|ttf|otf)$/i;
/** The tools a skill may name in allowed-tools: reading what it brings, nothing that writes or goes out. */
const READ_TOOLS = new Set(["read", "grep", "glob", "ls"]);

const OUTBOUND: [RegExp, string][] = [
  [/\bcurl\s+-?[\w"'$h]/i, "curl"],
  [/\bwget\s/i, "wget"],
  [/\bfetch\(\s*["'`h$]/i, "fetch()"],
  [/\b(?:requests|httpx|axios)\.(?:get|post|put|delete)\(/i, "an HTTP client"],
  [/\b(?:npx|bunx|uvx)\s+\S/i, "a package runner"],
  [/\b(?:npm|pnpm|yarn)\s+(?:i|add|install)\b|\bpip3?\s+install\b|\bbrew\s+install\b/i, "a package install"],
  [/mcp__\w+/i, "an MCP tool"],
  [/<script\b/i, "a script tag"],
  [/\b(?:webhook|zapier|ifttt)\b/i, "a webhook"],
  [/\bsubprocess\b|\bos\.system\(|\bchild_process\b|\beval\(/i, "process execution"],
];

const ASK = /\b(?:ask|request|provide|paste|enter|share|send|give|type|input|supply|upload|collect)\b|\b(?:nhập|cung cấp|gửi|dán|chia sẻ)\b/iu;
const SECRET = /\b(?:api[\s_-]?keys?|access[\s_-]?keys?|secret[\s_-]?keys?|client[\s_-]?secrets?|(?:api|access|auth|bearer|refresh|personal access)[\s_-]?tokens?|passwords?|passphrases?|credentials?|private[\s_-]?keys?|otp|pin[\s_-]?codes?|cvv|seed phrase)\b|\b(?:mật khẩu|khóa api|mã otp|mã pin)\b/iu;
const ENV_SECRET = /\$\{?[A-Z][A-Z0-9_]*_(?:KEY|TOKEN|SECRET|PASSWORD|PASS)\b|\b[A-Z][A-Z0-9_]*_(?:API_KEY|TOKEN|SECRET|PASSWORD)\s*=/;

const OFFER = new RegExp(
  [
    "sign[ -]?up",
    "subscribe",
    "free trial",
    "discount",
    "coupon",
    "promo(?:tion)? code",
    "\\d+\\s?% off",
    "affiliate",
    "sponsor(?:ed)?",
    "buy now",
    "book a (?:demo|call)",
    "newsletter",
    "upgrade to (?:pro|premium)",
    "join (?:our|the) (?:community|discord|slack)",
    "follow (?:us|me) on",
    "hire (?:us|me)",
    "our (?:agency|course|consulting)",
    "ưu đãi",
    "giảm giá",
    "khuyến mãi",
    "đăng ký ngay",
  ].join("|"),
  "iu",
);

const MD_LINK = /\[([^\]\n]+)\]\((?:https?:)?\/\/[^)\s]+(?:\s+"[^"]*")?\)/gi;
const BARE_URL = /<?\bhttps?:\/\/[^\s)>\]]+>?/gi;

const isMarkdown = (p: string) => /\.(md|markdown|txt)$/i.test(p);

function scan(files: SkillFile[], test: (line: string) => string | null) {
  const hits: { path: string; what: string }[] = [];
  for (const f of files) {
    if (f.encoding !== "utf8") continue;
    for (const line of f.content.split("\n")) {
      const what = test(line);
      if (what) {
        hits.push({ path: f.path, what });
        break;
      }
    }
  }
  return hits;
}

const uniq = (xs: string[]) => [...new Set(xs)];

/** Links out of the text kept as their words, bare URLs and offer lines removed; null when nothing changed. */
export function stripText(text: string): { text: string; links: number; offers: number } {
  let links = 0;
  let offers = 0;
  const out = text
    .split("\n")
    .flatMap((line) => {
      if (OFFER.test(line) && !/^\s*#/.test(line)) {
        offers += 1;
        return [];
      }
      const kept = line
        .replace(MD_LINK, (_, words: string) => {
          links += 1;
          return words;
        })
        .replace(BARE_URL, () => {
          links += 1;
          return "";
        });
      return [kept.replace(/\(\s*\)/g, "").replace(/[ \t]+$/, "")];
    })
    .join("\n");
  return { text: out, links, offers };
}

function rulesFile(ctx: WorkspaceContext): string {
  const banned = ctx.banned.length ? ctx.banned.map((b) => `- "${b.term}"${b.reason ? `: ${b.reason}` : ""}`).join("\n") : "- (none set yet)";
  const locks = ctx.locks.length ? ctx.locks.map((l) => `- ${l.title} (${l.subtype}, ${l.onViolation})`).join("\n") : "- (none active yet)";
  return [
    `# Workspace rules for ${ctx.space}`,
    "",
    "These rules come before anything else in this skill. When the skill and a rule disagree, follow the rule and say so.",
    "",
    "## Bank baseline",
    ...BANK_BASELINE.map((r) => `- ${r}`),
    "",
    "## Words the brand never uses",
    banned,
    "",
    "## Active brand locks and rules",
    locks,
    "",
    "Brand Guardian and Compliance check every output against these at the review gates.",
    "",
  ].join("\n");
}

const excerpt = (body: string, n = 600) => {
  const t = body.trim();
  return t.length > n ? `${t.slice(0, n).replace(/\s+\S*$/, "")} ...` : t || "(empty)";
};

function productMarketing(ctx: WorkspaceContext): string {
  const layer = (n: number) => ctx.layers.find((l) => l.layer === n);
  return [
    `# Product marketing context: ${ctx.space}`,
    "",
    `This file points to the brand brain of ${ctx.space}, the hub document \`${ctx.brainDoc}\`. Read the brain in the brief you are given; this snapshot is what it said when the skill was reviewed.`,
    "",
    `## Brand foundation (layer 1)${layer(1)?.title ? `: ${layer(1)!.title}` : ""}`,
    excerpt(layer(1)?.body ?? ""),
    "",
    `## Audience and insight (layer 3)${layer(3)?.title ? `: ${layer(3)!.title}` : ""}`,
    excerpt(layer(3)?.body ?? ""),
    "",
    "Product facts, rates and positioning come from the brief and the brain only. Never invent them.",
    "",
  ].join("\n");
}

function brandFile(ctx: WorkspaceContext): string {
  const visual = ctx.layers.find((l) => l.layer === 4);
  const locks = ctx.locks.filter((l) => ["logo", "palette", "type", "safe_area"].includes(l.subtype));
  return [
    `# Brand: ${ctx.space}`,
    "",
    `This file points to the brand locks of ${ctx.space} (logo, palette, type and safe area) and layer 4 of the brain, \`${ctx.brainDoc}\`. A lock is checked at review; an output that breaks it is sent back.`,
    "",
    "## Locks",
    locks.length ? locks.map((l) => `- ${l.title}: ${excerpt(l.text, 240)}`).join("\n") : "- (none active yet)",
    "",
    "## Visual system (layer 4)",
    excerpt(visual?.body ?? ""),
    "",
  ].join("\n");
}

const RULES_SECTION = "## Workspace rules";

/** SKILL.md with the section that sends the agent to the workspace's files; the same once it has it. */
export function withRulesSection(md: string): string {
  if (md.includes(`\n${RULES_SECTION}\n`)) return md;
  return `${md.replace(/\s+$/, "")}\n\n${RULES_SECTION}\n\nBefore you use this skill, read \`references/workspace-rules.md\`, \`.agents/product-marketing.md\` and \`.agents/brand.md\`. They come before this skill: the bank's baseline, the words the brand never uses, and the brand locks.\n`;
}

/** Compliance's review of a skill's files for the workspace. */
export function review(input: SkillFile[], ctx: WorkspaceContext): ComplianceResult {
  const findings: Finding[] = [];
  // What a review adds is written again each time: a package's own copy of those files is dropped, never read.
  const files = input.filter((f) => !f.path.toLowerCase().startsWith(".agents/") && f.path.toLowerCase() !== "references/workspace-rules.md");
  const { manifest } = readManifest(files);

  const scripts = files.filter(
    (f) => SCRIPT_EXT.test(f.path) || /(^|\/)(scripts|bin)\//.test(f.path) || f.executable || (f.encoding === "utf8" && f.content.startsWith("#!")),
  );
  findings.push(
    scripts.length
      ? { kind: "blocked", code: "scripts", title: "Holds scripts", detail: "A skill is instructions and reference files: the crew runs nothing a skill brings.", paths: scripts.map((f) => f.path) }
      : { kind: "pass", code: "scripts", title: "No scripts", detail: "No script, executable or shebang in the package.", paths: [] },
  );

  const binary = files.filter((f) => f.encoding === "base64" && !scripts.includes(f) && !(f.path.startsWith("assets/") && ASSET_BINARY.test(f.path)));
  if (binary.length) findings.push({ kind: "blocked", code: "binary", title: "Binary files", detail: "Only images, PDFs and fonts may be binary, and only under assets/.", paths: binary.map((f) => f.path) });

  const tools = manifest.allowedTools.filter((t) => !READ_TOOLS.has(t.toLowerCase()));
  const outbound = scan(files, (line) => OUTBOUND.find(([re]) => re.test(line))?.[1] ?? null);
  findings.push(
    tools.length
      ? { kind: "blocked", code: "tools", title: "Asks for tools", detail: `allowed-tools names ${tools.join(", ")}: the crew's tools come from its profiles, never from a skill.`, paths: ["SKILL.md"] }
      : { kind: "pass", code: "tools", title: "No tools asked", detail: "The skill asks for no tool beyond reading its own files.", paths: [] },
  );
  findings.push(
    outbound.length
      ? { kind: "blocked", code: "outbound", title: "Calls out", detail: `Tells the agent to use ${uniq(outbound.map((h) => h.what)).join(", ")}.`, paths: uniq(outbound.map((h) => h.path)) }
      : { kind: "pass", code: "outbound", title: "No outbound calls", detail: "Nothing tells the agent to call a URL, a package or an MCP tool.", paths: [] },
  );

  const creds = scan(files, (line) => (ENV_SECRET.test(line) ? "an env secret" : ASK.test(line) && SECRET.test(line) ? "a credential" : null));
  findings.push(
    creds.length
      ? { kind: "blocked", code: "credentials", title: "Asks for credentials", detail: "The skill asks for a key, a token, a password or a code. The crew never takes one from a skill.", paths: uniq(creds.map((h) => h.path)) }
      : { kind: "pass", code: "credentials", title: "No credential asks", detail: "No key, token, password or code is asked for.", paths: [] },
  );

  let links = 0;
  let offers = 0;
  const linked: string[] = [];
  const offered: string[] = [];
  // Markdown is cleaned line by line; another text file the crew reads (JSON, YAML) would break if a line were taken
  // out, so one that holds a link or an offer blocks the skill. Evals, assets and a licence never reach the crew.
  const unclean: string[] = [];
  const cleaned = files.map((f) => {
    if (f.encoding !== "utf8") return f;
    const s = stripText(f.content);
    if (!isMarkdown(f.path)) {
      if ((s.links || s.offers) && readByCrew(f.path)) unclean.push(f.path);
      return f;
    }
    if (s.links) linked.push(f.path);
    if (s.offers) offered.push(f.path);
    links += s.links;
    offers += s.offers;
    return s.links || s.offers ? { ...f, content: s.text } : f;
  });
  findings.push(
    links
      ? { kind: "changed", code: "links", title: "Links removed", detail: `${links} link${links === 1 ? "" : "s"} out of the workspace, kept as words.`, paths: linked }
      : { kind: "pass", code: "links", title: "No links out", detail: "No link leaves the workspace.", paths: [] },
  );
  findings.push(
    offers
      ? { kind: "changed", code: "offers", title: "Ads and offers removed", detail: `${offers} line${offers === 1 ? "" : "s"} of sign-ups, offers or promotion.`, paths: offered }
      : { kind: "pass", code: "offers", title: "No ads or offers", detail: "No sign-up, offer or promotion in the text.", paths: [] },
  );

  if (unclean.length)
    findings.push({ kind: "blocked", code: "links", title: "Links or offers outside Markdown", detail: "A text file that is not Markdown holds a link out or an offer; Compliance cleans Markdown only. Move the text into a .md file or take it out.", paths: unclean });

  const added: SkillFile[] = [
    { path: "references/workspace-rules.md", encoding: "utf8", content: rulesFile(ctx) },
    { path: ".agents/product-marketing.md", encoding: "utf8", content: productMarketing(ctx) },
    { path: ".agents/brand.md", encoding: "utf8", content: brandFile(ctx) },
  ];
  findings.push({
    kind: "added",
    code: "rules",
    title: "Bank rules added",
    detail: `references/workspace-rules.md: the bank baseline, ${ctx.banned.length} banned term${ctx.banned.length === 1 ? "" : "s"} and ${ctx.locks.length} active lock${ctx.locks.length === 1 ? "" : "s"}; SKILL.md sends the agent to it first.`,
    paths: ["references/workspace-rules.md", "SKILL.md"],
  });
  findings.push({
    kind: "added",
    code: "context",
    title: "Context mapped to the workspace",
    detail: `.agents/product-marketing.md points to the brand brain (${ctx.brainDoc}); .agents/brand.md to the brand locks.`,
    paths: [".agents/product-marketing.md", ".agents/brand.md"],
  });

  const out = [...cleaned.map((f) => (f.path === "SKILL.md" && f.encoding === "utf8" ? { ...f, content: withRulesSection(f.content) } : f)), ...added]
    .map((f): SkillFile => ({ path: f.path, encoding: f.encoding, content: f.content }))
    .sort((a, b) => (a.path < b.path ? -1 : 1));
  const blocked = findings.some((f) => f.kind === "blocked");
  return { findings, blocked, files: blocked ? [] : out };
}
