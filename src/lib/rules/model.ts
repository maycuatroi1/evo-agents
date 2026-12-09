import { z } from "zod";
import { fold, occurrences } from "../brain/check";
import { figuresIn, hasDisclaimer, offFonts, offPalette, outsideSafeArea, PALETTE_TOLERANCE, type ImageFacts } from "./measure";

// Brand locks and rules: what a space's brand keeps fixed (a logo, a palette, a typeface) and what it never lets
// through (inside the safe area, banned content, banned claims). Anyone writes one in plain words, Vietnamese or
// English; Brand Guardian, as a hub run, translates the words into checks and dry-runs them on the space's latest
// versions; a Creative Director approves before it binds. Once active, a block rule fails the review's banned gate
// and names itself there, and a locked asset never leaves through a connector call. Pure and browser-safe.

export const RULE_KINDS = ["lock", "rule", "claim"] as const;
export type RuleKind = (typeof RULE_KINDS)[number];
export const RULE_SUBTYPES = ["logo", "palette", "type", "safe_area", "banned_content", "banned_claims"] as const;
export type RuleSubtype = (typeof RULE_SUBTYPES)[number];
export const ON_VIOLATION = ["block", "warn"] as const;
export type OnViolation = (typeof ON_VIOLATION)[number];
export const RULE_STATUSES = ["translating", "draft", "pending", "active", "rejected", "failed", "retired"] as const;
export type RuleStatus = (typeof RULE_STATUSES)[number];
/** The formats a rule applies to; "all" for every one. */
export const RULE_SCOPES = ["all", "kv", "social", "storyboard", "pr"] as const;
export type RuleScope = (typeof RULE_SCOPES)[number];

/** The kind a subtype belongs to: logo, palette and type are locks; banned claims are a claim list. */
export function kindOf(subtype: RuleSubtype): RuleKind {
  return subtype === "logo" || subtype === "palette" || subtype === "type" ? "lock" : subtype === "banned_claims" ? "claim" : "rule";
}

export const CheckSchema = z.discriminatedUnion("kind", [
  /** None of the phrases may appear in a version's body or note. */
  z.object({ kind: z.literal("phrases_absent"), label: z.string().trim().min(1).max(300), phrases: z.array(z.string().trim().min(1).max(120)).min(1).max(40) }),
  /** The attached assets never leave in a prompt or as an input: governedCall enforces it, the review sees it kept. */
  z.object({ kind: z.literal("kept_out"), label: z.string().trim().min(1).max(300) }),
  /** A question about the version's image, asked through a governed connector call. */
  z.object({ kind: z.literal("image"), label: z.string().trim().min(1).max(300), question: z.string().trim().min(1).max(500) }),
  /** Where the master logo sits on a composed still: the corner, its width and its margin as shares of the shorter side, and the white file for dark tones. */
  z.object({
    kind: z.literal("logo_placement"),
    label: z.string().trim().min(1).max(300),
    zone: z.enum(["top-left", "top-right", "bottom-left", "bottom-right"]),
    sizeShare: z.number().min(0.05).max(0.5),
    marginShare: z.number().min(0).max(0.2),
    whiteAssetId: z.string().uuid().optional(),
  }),
  /** A copy that states a figure (a rate, an amount, a term) carries one of the disclaimers. */
  z.object({ kind: z.literal("figures_disclaimer"), label: z.string().trim().min(1).max(300), disclaimers: z.array(z.string().trim().min(1).max(200)).min(1).max(20) }),
  /** Every colour of the still sits within `tolerance` of a palette colour, measured from the file. */
  z.object({
    kind: z.literal("palette_match"),
    label: z.string().trim().min(1).max(300),
    colors: z.array(z.string().regex(/^#[0-9a-fA-F]{6}$/)).min(1).max(24),
    tolerance: z.number().min(0).max(120).optional(),
  }),
  /** Every typeface of the still is one of these, measured from the file. */
  z.object({ kind: z.literal("fonts_only"), label: z.string().trim().min(1).max(300), fonts: z.array(z.string().trim().min(1).max(80)).min(1).max(12) }),
  /** No copy or logo enters the margin, a share of the shorter side, measured from the file. */
  z.object({ kind: z.literal("safe_margin"), label: z.string().trim().min(1).max(300), marginShare: z.number().min(0).max(0.25) }),
]);
export type Check = z.infer<typeof CheckSchema>;
export type LogoPlacement = Extract<Check, { kind: "logo_placement" }>;

/** The placement a brand lock lays down for its logo; none when the lock leaves it to the Flow node. */
export function logoPlacementOf(rule: Pick<BrandRule, "checks">): LogoPlacement | null {
  return rule.checks.find((c): c is LogoPlacement => c.kind === "logo_placement") ?? null;
}

export const TranslationSchema = z.object({
  subtype: z.enum(RULE_SUBTYPES),
  title: z.string().trim().min(1).max(160),
  scope: z.array(z.enum(RULE_SCOPES)).min(1).max(5),
  onViolation: z.enum(ON_VIOLATION),
  checks: z.array(CheckSchema).min(1).max(12),
});
export type Translation = z.infer<typeof TranslationSchema>;

/** The Brand Guardian run that translates the words: on the hub, or the sandbox stand-in with no hub project. */
export interface RuleTranslationRun {
  mode: "hub" | "sandbox";
  taskId: string | null;
  state: string;
  error?: string | null;
}

export type DryOutcome = "pass" | "block" | "warn" | "unchecked";
export interface DryRunItem {
  versionId: string;
  campaign: string;
  format: string;
  version: number;
  outcome: DryOutcome;
  detail: string | null;
}
export interface DryRun {
  at: string;
  items: DryRunItem[];
  pass: number;
  block: number;
  warn: number;
}

export interface BrandRule {
  id: string;
  kind: RuleKind;
  subtype: RuleSubtype;
  title: string;
  text: string;
  scope: RuleScope[];
  onViolation: OnViolation;
  status: RuleStatus;
  checks: Check[];
  assetIds: string[];
}

/** The words a translation run gets: the rule as written and the attached assets' names. */
export function translationPrompt(text: string, assets: { id: string; name: string }[]): string {
  return [
    "You are Brand Guardian. Translate this brand lock or rule, written in plain words, into checks.",
    `Answer with one JSON object: {"subtype": one of ${RULE_SUBTYPES.join("|")}, "title": short, "scope": [${RULE_SCOPES.join("|")}],`,
    ` "onViolation": "block"|"warn", "checks": [{"kind":"phrases_absent","label","phrases":[...]} | {"kind":"kept_out","label"} | {"kind":"image","label","question"}`,
    `  | {"kind":"figures_disclaimer","label","disclaimers":[...]} | {"kind":"palette_match","label","colors":["#rrggbb"]} | {"kind":"fonts_only","label","fonts":[...]} | {"kind":"safe_margin","label","marginShare":0.06}]}.`,
    "Put a measured check (palette_match, fonts_only, safe_margin) before the image question it backs: it runs first, without a model.",
    "Keep the language of the words in the labels.",
    "",
    "Words:",
    text,
    ...(assets.length ? ["", "Attached assets:", ...assets.map((a) => `- ${a.id} ${a.name}`)] : []),
  ].join("\n");
}

/** The last JSON object of a run's output that reads as a translation; null when there is none. */
export function parseTranslation(output: string | null | undefined): Translation | null {
  if (!output) return null;
  for (let end = output.lastIndexOf("}"); end >= 0; end = end > 0 ? output.lastIndexOf("}", end - 1) : -1) {
    for (let start = output.lastIndexOf("{", end); start >= 0; start = start > 0 ? output.lastIndexOf("{", start - 1) : -1) {
      try {
        const parsed = TranslationSchema.safeParse(JSON.parse(output.slice(start, end + 1)));
        if (parsed.success) return parsed.data;
      } catch {
        // Not JSON from here: an earlier brace may open it.
      }
    }
  }
  return null;
}

const has = (folded: string, words: string[]) => words.some((w) => new RegExp(`(?<![\\p{L}\\p{N}])${w}`, "u").test(folded));

/** The quoted phrases of the words, straight or curly quotes. */
export function quotedPhrases(text: string): string[] {
  return [...new Set([...text.matchAll(/["“”«»]([^"“”«»]{2,120})["“”«»]/g)].map((m) => m[1]!.trim()).filter(Boolean))];
}

/** What a disclaimer rule looks for when its words quote none. */
export const DEFAULT_DISCLAIMERS = ["điều kiện áp dụng", "điều khoản và điều kiện", "terms and conditions", "conditions apply", "*"];
/** The margin a safe-area rule keeps when its words give no share. */
export const SAFE_MARGIN = 0.06;

/** The sandbox stand-in of Brand Guardian: reads the words for what they lock or forbid, in Vietnamese or English. */
export function sandboxTranslate(text: string, assetIds: string[]): Translation {
  const f = fold(text);
  const quoted = quotedPhrases(text);
  const warn = has(f, ["warn", "canh bao", "nhac"]);
  const onViolation: OnViolation = warn ? "warn" : "block";
  const scope = RULE_SCOPES.filter((s) => s !== "all" && new RegExp(`(?<![\\p{L}])${s}(?![\\p{L}])`, "u").test(f));
  const scopes: RuleScope[] = scope.length ? scope : ["all"];
  const first = text.trim().split(/\n/)[0]!.slice(0, 120);
  const keep = { kind: "kept_out" as const, label: "Never sent to an outside model" };
  if (has(f, ["disclaimer", "mien tru", "chu thich", "dieu kien ap dung", "dieu khoan"]) && (has(f, ["con so", "so lieu", "lai suat", "figure", "number", "rate"]) || /%/.test(text))) {
    return { subtype: "banned_claims", title: first, scope: scopes, onViolation, checks: [{ kind: "figures_disclaimer", label: "A figure carries its disclaimer", disclaimers: quoted.length ? quoted : DEFAULT_DISCLAIMERS }] };
  }
  if (has(f, ["vung an toan", "safe area", "safe zone", "cach mep"])) {
    const pct = /(\d+(?:[.,]\d+)?)\s?%/.exec(text);
    const marginShare = pct ? Math.min(0.25, Number(pct[1]!.replace(",", ".")) / 100) : SAFE_MARGIN;
    return {
      subtype: "safe_area",
      title: first,
      scope: scopes,
      onViolation,
      checks: [
        { kind: "safe_margin", label: `Text and logo at least ${Math.round(marginShare * 100)}% from the edge`, marginShare },
        { kind: "image", label: "Text and logo inside the safe area", question: `Do the text and the logo stay inside the safe area? ${first}` },
      ],
    };
  }
  if (has(f, ["logo", "bieu trung"])) {
    return { subtype: "logo", title: first, scope: scopes, onViolation, checks: [...(assetIds.length ? [keep] : []), { kind: "image", label: "The logo is the approved file, unaltered", question: `Is the logo the approved one, not redrawn, recoloured or stretched? ${first}` }] };
  }
  if (has(f, ["mau", "palette", "colou?r"]) || /#[0-9a-f]{6}\b/i.test(text)) {
    const hexes = [...new Set(text.match(/#[0-9a-f]{6}\b/gi) ?? [])];
    const measured: Check[] = hexes.length ? [{ kind: "palette_match", label: `Colours within ${PALETTE_TOLERANCE} of ${hexes.join(", ")}`, colors: hexes }] : [];
    return { subtype: "palette", title: first, scope: scopes, onViolation, checks: [...(assetIds.length ? [keep] : []), ...measured, { kind: "image", label: hexes.length ? `Only the palette ${hexes.join(", ")}` : "Only the brand palette", question: `Does the image use only the brand palette${hexes.length ? ` ${hexes.join(", ")}` : ""}? ${first}` }] };
  }
  if (has(f, ["font", "phong", "typeface", "kieu chu", "chu "])) {
    const named = quoted.length ? quoted : [...text.matchAll(/(?:font|phông|phong|typeface)\s+([A-Z][\w-]*(?:\s[A-Z][\w-]*)?)/g)].map((m) => m[1]!);
    const measured: Check[] = named.length ? [{ kind: "fonts_only", label: `Only ${named.join(", ")}`, fonts: named }] : [];
    return { subtype: "type", title: first, scope: scopes, onViolation, checks: [...(assetIds.length ? [keep] : []), ...measured, { kind: "image", label: "Only the brand typefaces", question: `Is every text set in the brand typefaces? ${first}` }] };
  }
  if (quoted.length && has(f, ["claim", "cam ket", "hua", "dam bao", "promise", "guarantee", "tuyen bo"])) {
    return { subtype: "banned_claims", title: first, scope: scopes, onViolation, checks: [{ kind: "phrases_absent", label: "No banned claim", phrases: quoted }] };
  }
  return {
    subtype: "banned_content",
    title: first,
    scope: scopes,
    onViolation,
    checks: quoted.length
      ? [{ kind: "phrases_absent", label: "No banned content", phrases: quoted }]
      : [{ kind: "image", label: "No banned content in the image", question: first }],
  };
}

/** A version as the rules read it. */
export interface RuleTarget {
  id: string;
  format: string;
  body: string | null;
  note: string | null;
  assetId?: string | null;
  /** The still as measured from its file; null or absent when it could not be (a raster image, no file). */
  facts?: ImageFacts | null;
}

export interface Violation {
  ruleId: string;
  title: string;
  onViolation: OnViolation;
  versionId: string;
  format: string;
  detail: string;
  /** An image check with no verdict yet: it holds the version, and is not counted as a hit. */
  unchecked?: boolean;
}

/** The verdict of an image check on a version, as a governed call gave it. */
export interface ImageVerdict {
  ruleId: string;
  versionId: string;
  outcome: DryOutcome;
  detail: string | null;
}

export function appliesTo(rule: Pick<BrandRule, "scope">, format: string): boolean {
  return rule.scope.includes("all") || rule.scope.includes(format as RuleScope);
}

const MEASURED = ["palette_match", "fonts_only", "safe_margin"] as const;
const isMeasured = (c: Check) => (MEASURED as readonly string[]).includes(c.kind);

/** What the measured checks of a rule find on a version's still, without a model; null when the rule has none, or the
 * still could not be measured. */
export function measuredHits(rule: Pick<BrandRule, "checks">, v: Pick<RuleTarget, "facts">): string[] | null {
  const checks = rule.checks.filter(isMeasured);
  if (!checks.length || !v.facts) return null;
  const facts = v.facts;
  const found: string[] = [];
  for (const c of checks) {
    if (c.kind === "palette_match") {
      const off = offPalette(facts, c.colors, c.tolerance ?? PALETTE_TOLERANCE);
      if (off.length) found.push(`off the palette: ${off.join(", ")}`);
    } else if (c.kind === "fonts_only") {
      const off = offFonts(facts, c.fonts);
      if (off.length) found.push(`typeface not of the brand: ${off.join(", ")}`);
    } else if (c.kind === "safe_margin") {
      const out = outsideSafeArea(facts, c.marginShare);
      if (out.length) found.push(`outside the safe area: ${out.join(", ")}`);
    }
  }
  return found;
}

/** Whether the vision model still needs to look at the version: the measured checks found nothing, or could not run. */
export function needsVision(rule: Pick<BrandRule, "checks">, v: Pick<RuleTarget, "assetId" | "facts">): boolean {
  if (!v.assetId || !rule.checks.some((c) => c.kind === "image")) return false;
  return !measuredHits(rule, v)?.length;
}

/** One rule on one version: its outcome and why. Text checks and the measured checks run here, first; an image check
 * reads the verdict given, and is not needed once a measured check failed. */
export function checkVersion(rule: BrandRule, v: RuleTarget, images: ImageVerdict[] = []): { outcome: DryOutcome; detail: string | null } {
  const text = [v.body, v.note].filter(Boolean).join("\n");
  const found: string[] = [];
  let unchecked: string | null = null;
  const measured = v.assetId ? measuredHits(rule, v) : null;
  if (measured) found.push(...measured);
  else if (v.assetId && rule.checks.some(isMeasured) && !rule.checks.some((c) => c.kind === "image")) unchecked = "the image could not be measured";
  for (const c of rule.checks) {
    if (c.kind === "phrases_absent") {
      for (const p of c.phrases) {
        const n = occurrences(text, p);
        if (n) found.push(`"${p}" x${n}`);
      }
    } else if (c.kind === "figures_disclaimer") {
      const figures = figuresIn(text);
      if (figures.length && !hasDisclaimer(text, c.disclaimers)) found.push(`${figures.join(", ")} without a disclaimer`);
    } else if (c.kind === "image" && v.assetId && !measured?.length) {
      const verdict = images.find((i) => i.ruleId === rule.id && i.versionId === v.id);
      if (!verdict || verdict.outcome === "unchecked") unchecked = verdict?.detail ?? "the image check has not answered";
      else if (verdict.outcome !== "pass") found.push(verdict.detail ?? c.label);
    }
  }
  if (found.length) return { outcome: rule.onViolation, detail: found.join(", ") };
  return unchecked ? { outcome: "unchecked", detail: unchecked } : { outcome: "pass", detail: null };
}

/** The active rules' violations on the live versions; a draft or pending rule binds nothing. An image check with no
 * verdict yet counts as broken, as a missing DLP inspection does: a blocking rule holds the version until its check
 * answers, a warning rule warns. */
export function evaluateRules(rules: BrandRule[], heads: RuleTarget[], images: ImageVerdict[] = []): Violation[] {
  const out: Violation[] = [];
  for (const rule of rules.filter((r) => r.status === "active")) {
    for (const v of heads.filter((h) => appliesTo(rule, h.format))) {
      const { outcome, detail } = checkVersion(rule, v, images);
      if (outcome === "pass") continue;
      const onViolation = outcome === "unchecked" ? rule.onViolation : outcome;
      out.push({ ruleId: rule.id, title: rule.title, onViolation, versionId: v.id, format: v.format, detail: outcome === "unchecked" ? `not checked yet: ${detail ?? "no verdict"}` : (detail ?? ""), ...(outcome === "unchecked" ? { unchecked: true } : {}) });
    }
  }
  return out;
}

/** How many versions the dry run reads: the latest of the space. */
export const DRY_RUN_SIZE = 20;

/** A rule, as translated, on the space's latest versions: what it would do once it binds. */
export function dryRun(rule: BrandRule, versions: (RuleTarget & { campaign: string; version: number })[], images: ImageVerdict[] = [], now = new Date()): DryRun {
  const items = versions.slice(0, DRY_RUN_SIZE).map((v): DryRunItem => {
    if (!appliesTo(rule, v.format)) return { versionId: v.id, campaign: v.campaign, format: v.format, version: v.version, outcome: "pass", detail: "out of scope" };
    const { outcome, detail } = checkVersion(rule, v, images);
    return { versionId: v.id, campaign: v.campaign, format: v.format, version: v.version, outcome, detail };
  });
  return { at: now.toISOString(), items, pass: items.filter((i) => i.outcome === "pass").length, block: items.filter((i) => i.outcome === "block").length, warn: items.filter((i) => i.outcome === "warn").length };
}

export const RULE_ACTIONS = ["send", "approve", "reject", "retire", "edit"] as const;
export type RuleAction = (typeof RULE_ACTIONS)[number];
/** A space role, ranked as src/db/access.ts ranks it; kept here so the screen can show the same refusal. */
export type Role = "viewer" | "member" | "team_lead" | "creative_director" | "cmo";
const RANK: Record<Role, number> = { viewer: 0, member: 1, team_lead: 2, creative_director: 3, cmo: 4 };
const atLeast = (role: Role, needed: Role) => RANK[role] >= RANK[needed];

/** Why `role` may not take `action` on the rule now; null when it may. Anyone adds and sends for approval; only a
 * Creative Director, or the CMO, makes a rule bind, sends it back or retires it. */
export function ruleRefusal(rule: Pick<BrandRule, "status">, action: RuleAction, role: Role): string | null {
  const cd = atLeast(role, "creative_director");
  switch (action) {
    case "send":
      if (!atLeast(role, "member")) return "a viewer cannot send a rule for approval";
      return rule.status === "draft" ? null : `a rule ${rule.status} cannot be sent for approval`;
    case "edit":
      if (!atLeast(role, "member")) return "a viewer cannot edit a rule";
      return ["draft", "pending", "rejected", "failed"].includes(rule.status) ? null : `a rule ${rule.status} cannot be edited`;
    case "approve":
      if (!cd) return "only a Creative Director approves a lock or a rule";
      return rule.status === "pending" ? null : "only a rule sent for approval can be approved";
    case "reject":
      if (!cd) return "only a Creative Director sends a lock or a rule back";
      return rule.status === "pending" ? null : "only a rule sent for approval can be sent back";
    case "retire":
      if (!cd) return "only a Creative Director retires a lock or a rule";
      return rule.status === "active" ? null : "only an active rule can be retired";
  }
}

/** The status an allowed action leads to. */
export function nextStatus(action: RuleAction): RuleStatus {
  return { send: "pending", approve: "active", reject: "rejected", retire: "retired", edit: "translating" }[action] as RuleStatus;
}

const FILE_NAME = /^[^\s/]+\.[a-z0-9]{2,5}$/;

/** An asset a lock keeps: its id, where it is stored and what it is called. */
export interface LockedAsset {
  id: string;
  objectKey: string;
  name: string;
  ruleId: string;
  ruleTitle: string;
}

/** The locked asset a connector call would carry out, in its prompt, its input image or its input assets; null when
 * it carries none. A name matches only when it is a file name (it has an extension): a prompt that only speaks of
 * "the brand logo" carries no file. */
export function lockedAssetHit(prompt: string, request: { imageUrl?: string | null } | undefined, inputAssetIds: string[] | undefined, locked: LockedAsset[]): LockedAsset | null {
  const p = fold(prompt);
  const url = request?.imageUrl ?? "";
  for (const a of locked) {
    if (inputAssetIds?.includes(a.id)) return a;
    if (url && (url.includes(a.id) || url.includes(a.objectKey))) return a;
    if (p.includes(a.id.toLowerCase()) || p.includes(fold(a.objectKey))) return a;
    const name = fold(a.name).trim();
    if (FILE_NAME.test(name) && (p.includes(name) || fold(url).includes(name))) return a;
  }
  return null;
}
