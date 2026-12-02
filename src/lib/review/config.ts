import { z } from "zod";
import { ROLE_RANK, type Role } from "../../db/access";
import { DEFAULT_GATES, GATE_KEYS, enabledGates, type GateKey } from "./gates";

// How a campaign is reviewed: the chain of sign-off levels and the gates that run before an approval. A space sets
// both for its campaigns; one campaign may set its own. A level names its label and either the least role that may
// sign it or the one person who signs it (a Legal level, say). With nothing set, the chain is the three levels the
// workspace always had (Team lead, Creative Director, CMO) and the gates are the machine checks and the rights gate:
// the keys of those three levels are what the signatures made before chains existed hold, so they read the same.

export const MAX_LEVELS = 5;

export interface Level {
  /** Stable within the chain: what a signature names. */
  key: string;
  label: string;
  /** The least role in the space that may sign this level. */
  minRole?: Role | null;
  /** The member who signs this level, whatever their role. */
  assignee?: string | null;
}

export type Chain = Level[];

export const DEFAULT_CHAIN: Chain = [
  { key: "team_lead", label: "Team lead", minRole: "team_lead" },
  { key: "creative_director", label: "Creative Director", minRole: "creative_director" },
  { key: "cmo", label: "CMO", minRole: "cmo" },
];

export interface ReviewConfig {
  chain: Chain;
  gates: GateKey[];
}

/** What a space or a campaign stores: either part may be left to the level above. */
export interface ReviewConfigPatch {
  chain?: Chain | null;
  gates?: GateKey[] | null;
}

const ROLES = Object.keys(ROLE_RANK) as [Role, ...Role[]];

export const LevelSchema = z
  .object({
    key: z
      .string()
      .trim()
      .regex(/^[a-z0-9][a-z0-9_-]{0,39}$/, "a level key is lowercase letters, digits, - and _"),
    label: z.string().trim().min(1).max(60),
    minRole: z.enum(ROLES).nullable().optional(),
    assignee: z.string().uuid().nullable().optional(),
  })
  .refine((l) => Boolean(l.minRole) || Boolean(l.assignee), { message: "a level names a least role or the person who signs it" })
  .refine((l) => l.minRole !== "viewer", { message: "a viewer signs no level" });

export const ChainSchema = z
  .array(LevelSchema)
  .min(1, "a chain has at least one level")
  .max(MAX_LEVELS, `a chain has at most ${MAX_LEVELS} levels`)
  .refine((c) => new Set(c.map((l) => l.key)).size === c.length, { message: "two levels share a key" });

export const GatesSchema = z.array(z.string()).max(GATE_KEYS.length * 2).refine((g) => g.every((k) => (GATE_KEYS as readonly string[]).includes(k)), {
  message: "unknown gate",
});

export const ReviewConfigPatchSchema = z.object({
  chain: ChainSchema.nullable().optional(),
  gates: GatesSchema.nullable().optional(),
});

/** A stored patch, or an empty one when it does not have the shape: a bad row never stops a review. */
export function patchOf(v: unknown): ReviewConfigPatch {
  const got = ReviewConfigPatchSchema.safeParse(v ?? {});
  if (!got.success) return {};
  const out: ReviewConfigPatch = {};
  if (got.data.chain) out.chain = got.data.chain.map(cleanLevel);
  if (got.data.gates) out.gates = enabledGates(got.data.gates);
  return out;
}

function cleanLevel(l: z.infer<typeof LevelSchema>): Level {
  return { key: l.key, label: l.label, ...(l.minRole ? { minRole: l.minRole } : {}), ...(l.assignee ? { assignee: l.assignee } : {}) };
}

/** The campaign's own choice over its space's, over the default; the DLP gate always on. */
export function resolveConfig(space: unknown, campaign?: unknown): ReviewConfig & { source: { chain: Source; gates: Source } } {
  const s = patchOf(space);
  const c = patchOf(campaign);
  const chain = c.chain ?? s.chain ?? DEFAULT_CHAIN;
  const gates = enabledGates(c.gates ?? s.gates ?? DEFAULT_GATES);
  return {
    chain,
    gates,
    source: { chain: c.chain ? "campaign" : s.chain ? "space" : "default", gates: c.gates ? "campaign" : s.gates ? "space" : "default" },
  };
}

export type Source = "campaign" | "space" | "default";

/** Whether a person may sign a level: its assignee, or anyone of its least role or above when it names no one. */
export function mayAct(level: Level, actor: { id: string; role: Role }): boolean {
  if (actor.role === "viewer") return false;
  if (level.assignee) return level.assignee === actor.id;
  return ROLE_RANK[actor.role] >= ROLE_RANK[level.minRole ?? "team_lead"];
}

/** Who may sign a level, in words, for a refusal. */
export function levelWho(level: Level): string {
  return level.assignee ? `the person named for ${level.label}` : `${level.label} (${level.minRole ?? "team_lead"} or above)`;
}

/** A stored patch after a change: a key set replaces, null clears it back to the level above, absent keeps it. Null
 * when nothing is left, so the row falls back whole. */
export function mergePatch(stored: unknown, change: z.infer<typeof ReviewConfigPatchSchema>): ReviewConfigPatch | null {
  const out: ReviewConfigPatch = { ...patchOf(stored) };
  if (change.chain === null) delete out.chain;
  else if (change.chain) out.chain = change.chain.map(cleanLevel);
  if (change.gates === null) delete out.gates;
  else if (change.gates) out.gates = enabledGates(change.gates);
  return out.chain || out.gates ? out : null;
}

/** The people a chain names, to check they are members before it is kept. */
export const assigneesOf = (patch: ReviewConfigPatch | null) => (patch?.chain ?? []).map((l) => l.assignee).filter((x): x is string => Boolean(x));
