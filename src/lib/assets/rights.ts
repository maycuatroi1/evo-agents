// Usage rights and provenance of a space's assets, the parts with no database: what state an asset's rights are in,
// whether it may enter a flow or a new version, how a prompt is redacted before it is kept, the catalog's filters and
// its CSV. The store (store.ts) and the routes only read and write what these decide.

export type AssetOrigin = "upload" | "generated" | "import";

/** ok: cleared; soon: runs out within 30 days; expired: ran out; none: no licence recorded. */
export type RightsState = "ok" | "soon" | "expired" | "none";

export const SOON_DAYS = 30;
const DAY = 86_400_000;

export const CHANNELS = ["social", "web", "ooh", "print", "video", "email", "branch"] as const;
export type Channel = (typeof CHANNELS)[number];

export interface Rights {
  licence: string | null;
  /** null with a licence: perpetual. */
  expiresAt: Date | string | null;
  channels: string[];
  regions: string[];
}

/** How a generated or imported asset was made. A flow and node come from the Flow canvas; a connector call alone has
 * the model and the prompt; an import names its source. The prompt is kept redacted (`redactPrompt`). */
export interface Provenance {
  connector?: string;
  model?: string;
  slot?: string | null;
  callId?: string | null;
  campaignId?: string | null;
  flow?: { id: string; name: string } | null;
  node?: { id: string; label: string } | null;
  prompt?: string | null;
  source?: { provider: string; path: string } | null;
}

export function rightsState(r: Rights, now = new Date()): RightsState {
  if (!r.licence?.trim()) return "none";
  if (r.expiresAt === null) return "ok";
  const end = new Date(r.expiresAt).getTime();
  if (Number.isNaN(end)) return "none";
  if (end <= now.getTime()) return "expired";
  return end - now.getTime() <= SOON_DAYS * DAY ? "soon" : "ok";
}

/** Why an asset may not enter a flow, a new version or a brand lock; null when it may. Only rights that ran out
 * refuse: an asset with no rights recorded is flagged in the catalog for someone to fill, as the assets uploaded
 * before rights were kept all are. */
export function unusableReason(name: string, r: Rights, now = new Date()): string | null {
  if (rightsState(r, now) !== "expired") return null;
  return `the usage rights of ${name} ran out on ${new Date(r.expiresAt!).toISOString().slice(0, 10)}`;
}

/** What a space does with an asset whose rights are not set: warn lets it through and flags it, block refuses it. */
export type UnlicensedPolicy = "warn" | "block";
export const UNLICENSED_POLICIES: readonly UnlicensedPolicy[] = ["warn", "block"];

/** Where an asset is about to be used, and the space's policy for assets with no rights. */
export interface UseOf {
  /** The channel it goes out on (one of CHANNELS); none: not known, not checked. */
  channel?: string | null;
  /** The region it goes out in; none: not known, not checked. "worldwide" in the rights covers every region. */
  region?: string | null;
  unlicensed?: UnlicensedPolicy;
}

export type UseVerdict =
  | { ok: true; warning: string | null }
  | { ok: false; code: "rights_expired" | "rights_missing" | "channel_not_allowed" | "region_not_allowed"; reason: string };

/** May an asset be used where `use` says, by its rights: refused when they ran out, when the channel or the region is
 * not among the licensed ones, and, under a block policy, when no rights are set. A missing licence under the warn
 * policy passes with a warning. Shared by the connector calls and the sign-off gates. */
export function assetUse(name: string, r: Rights, use: UseOf = {}, now = new Date()): UseVerdict {
  const state = rightsState(r, now);
  if (state === "expired") return { ok: false, code: "rights_expired", reason: unusableReason(name, r, now)! };
  if (state === "none") {
    if (use.unlicensed === "block") return { ok: false, code: "rights_missing", reason: `${name} has no usage rights recorded, and this space blocks unlicensed assets` };
    return { ok: true, warning: `${name} has no usage rights recorded` };
  }
  const channel = use.channel?.trim().toLowerCase();
  if (channel && !r.channels.map((c) => c.toLowerCase()).includes(channel)) {
    return { ok: false, code: "channel_not_allowed", reason: `the usage rights of ${name} do not cover the ${channel} channel` };
  }
  const region = use.region?.trim().toLowerCase();
  const regions = r.regions.map((x) => x.toLowerCase());
  if (region && !regions.includes("worldwide") && !regions.includes(region)) {
    return { ok: false, code: "region_not_allowed", reason: `the usage rights of ${name} do not cover the region ${region}` };
  }
  return { ok: true, warning: state === "soon" ? `the usage rights of ${name} run out on ${new Date(r.expiresAt!).toISOString().slice(0, 10)}` : null };
}

/** Consent of the people an image shows: an image with people enters a new version only with a model release. */
export interface Consent {
  showsPeople: boolean;
  modelRelease: string | null;
}

export function releaseGap(name: string, c: Consent): string | null {
  if (!c.showsPeople || c.modelRelease?.trim()) return null;
  return `${name} shows people and has no model release on file`;
}

export function parseConsent(v: unknown): { ok: true; consent: Consent } | { ok: false; error: string } {
  if (!v || typeof v !== "object") return { ok: false, error: "consent must be an object" };
  const o = v as Record<string, unknown>;
  if (typeof o.showsPeople !== "boolean") return { ok: false, error: "say whether the image shows people" };
  const release = typeof o.modelRelease === "string" ? o.modelRelease.replace(/\s+/g, " ").trim().slice(0, 300) : "";
  return { ok: true, consent: { showsPeople: o.showsPeople, modelRelease: o.showsPeople && release ? release : null } };
}

/** The rights of an asset a connector made: owned, perpetual, every channel and region. */
export const GENERATED_RIGHTS: Rights = { licence: "Own, generated", expiresAt: null, channels: [...CHANNELS], regions: ["worldwide"] };

/** What a rights form or a bulk action may set: a licence, an expiry (a date, or null for perpetual), channels and
 * regions. Returns the cleaned rights or what is wrong. Clearing the licence clears all four. */
export function parseRights(v: unknown): { ok: true; rights: Rights } | { ok: false; error: string } {
  if (!v || typeof v !== "object") return { ok: false, error: "rights must be an object" };
  const o = v as Record<string, unknown>;
  const licence = typeof o.licence === "string" ? o.licence.replace(/\s+/g, " ").trim().slice(0, 200) : null;
  if (!licence) return { ok: true, rights: { licence: null, expiresAt: null, channels: [], regions: [] } };
  let expiresAt: string | null = null;
  if (o.expiresAt !== null && o.expiresAt !== undefined && o.expiresAt !== "") {
    if (typeof o.expiresAt !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(o.expiresAt) || Number.isNaN(Date.parse(`${o.expiresAt}T00:00:00Z`))) {
      return { ok: false, error: "the expiry is a date YYYY-MM-DD, or empty for perpetual" };
    }
    // A licence runs to the end of its last day, UTC.
    expiresAt = new Date(Date.parse(`${o.expiresAt}T23:59:59.999Z`)).toISOString();
  }
  const list = (x: unknown) => (Array.isArray(x) ? [...new Set(x.filter((s): s is string => typeof s === "string").map((s) => s.trim().toLowerCase()).filter((s) => s && s.length <= 60))].slice(0, 30) : []);
  const channels = list(o.channels);
  const bad = channels.find((c) => !(CHANNELS as readonly string[]).includes(c));
  if (bad) return { ok: false, error: `unknown channel ${bad}` };
  const regions = list(o.regions);
  if (!channels.length || !regions.length) return { ok: false, error: "a licence needs at least one channel and one region" };
  return { ok: true, rights: { licence, expiresAt, channels, regions } };
}

/** A tag as kept: lower case, no leading #, letters, digits and hyphens. */
export function cleanTag(raw: string): string | null {
  const t = raw
    .trim()
    .replace(/^#+/, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}-]+/gu, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
  return t || null;
}

const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const PHONE = /\+?\d[\d\s.-]{7,}\d/g;
const ACCOUNT = /\b\d{9,19}\b/g;

/** The prompt as provenance keeps it: the DLP inspection already masked what its policy finds; this also masks the
 * names of locked assets, the people named, e-mail addresses and long numbers, and caps the length. */
export function redactPrompt(prompt: string, opts: { locked?: string[]; names?: string[] } = {}): string {
  let out = prompt.replace(/\s+/g, " ").trim();
  for (const n of opts.locked ?? []) if (n.trim()) out = out.split(n).join("[LOCKED]");
  for (const n of opts.names ?? []) if (n.trim().length > 1) out = out.replace(new RegExp(escapeRe(n.trim()), "gi"), "[NAME REMOVED]");
  out = out.replace(EMAIL, "[EMAIL]").replace(PHONE, "[NUMBER]").replace(ACCOUNT, "[NUMBER]");
  return out.length > 1000 ? `${out.slice(0, 999)}…` : out;
}

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// The catalog.

export interface CatalogAsset extends Rights {
  id: string;
  name: string;
  contentType: string;
  size: number | null;
  origin: AssetOrigin;
  tags: string[];
  collections: string[];
  createdAt: string;
  locked: boolean;
}

export type RightsFilter = "all" | RightsState;

export interface CatalogQuery {
  q?: string;
  rights?: RightsFilter;
  collection?: string | null;
  tag?: string | null;
  /** "needs" lists what needs someone's attention: rights expired or not set. */
  needs?: boolean;
}

/** The assets a query keeps: words in the name or a tag, a rights state, a collection, a tag. */
export function filterCatalog<T extends CatalogAsset>(list: readonly T[], q: CatalogQuery, now = new Date()): T[] {
  const words = (q.q ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  return list.filter((a) => {
    const state = rightsState(a, now);
    if (q.rights && q.rights !== "all" && state !== q.rights) return false;
    if (q.needs && state !== "expired" && state !== "none") return false;
    if (q.collection && !a.collections.includes(q.collection)) return false;
    if (q.tag && !a.tags.includes(q.tag)) return false;
    const hay = `${a.name} ${a.tags.join(" ")} ${a.licence ?? ""}`.toLowerCase();
    return words.every((w) => hay.includes(w.replace(/^#/, "")));
  });
}

/** Counts for the header and the filter chips. */
export function rightsCounts(list: readonly Rights[], now = new Date()): Record<RightsState, number> & { total: number; needs: number } {
  const out = { ok: 0, soon: 0, expired: 0, none: 0, total: list.length, needs: 0 };
  for (const a of list) out[rightsState(a, now)]++;
  out.needs = out.expired + out.none;
  return out;
}

function csvCell(v: string): string {
  const safe = /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** The catalog as CSV, the rows given, with each asset's rights state on the day. */
export function catalogCsv(list: readonly CatalogAsset[], now = new Date()): string {
  const head = ["id", "name", "type", "origin", "rights", "licence", "expires", "channels", "regions", "tags", "collections"];
  const lines = list.map((a) =>
    [
      a.id,
      a.name,
      a.contentType,
      a.origin,
      rightsState(a, now),
      a.licence ?? "",
      a.expiresAt ? new Date(a.expiresAt).toISOString().slice(0, 10) : a.licence ? "perpetual" : "",
      a.channels.join(" "),
      a.regions.join(" "),
      a.tags.join(" "),
      a.collections.join(" "),
    ]
      .map(csvCell)
      .join(","),
  );
  return [head.join(","), ...lines].join("\r\n") + "\r\n";
}

// Bulk actions.

export type BulkAction =
  | { kind: "tag"; tag: string }
  | { kind: "untag"; tag: string }
  | { kind: "collect"; collectionId: string }
  | { kind: "uncollect"; collectionId: string }
  | { kind: "rights"; rights: Rights };

export const MAX_BULK = 500;

export function parseBulk(v: unknown): { ok: true; ids: string[]; action: BulkAction } | { ok: false; error: string } {
  if (!v || typeof v !== "object") return { ok: false, error: "bad request" };
  const o = v as Record<string, unknown>;
  const ids = Array.isArray(o.ids) ? [...new Set(o.ids.filter((x): x is string => typeof x === "string" && /^[0-9a-f-]{36}$/.test(x)))] : [];
  if (!ids.length) return { ok: false, error: "pick at least one asset" };
  if (ids.length > MAX_BULK) return { ok: false, error: `at most ${MAX_BULK} assets at once` };
  const a = (o.action ?? {}) as Record<string, unknown>;
  if (a.kind === "tag" || a.kind === "untag") {
    const tag = typeof a.tag === "string" ? cleanTag(a.tag) : null;
    return tag ? { ok: true, ids, action: { kind: a.kind, tag } } : { ok: false, error: "a tag is needed" };
  }
  if (a.kind === "collect" || a.kind === "uncollect") {
    return typeof a.collectionId === "string" && /^[0-9a-f-]{36}$/.test(a.collectionId)
      ? { ok: true, ids, action: { kind: a.kind, collectionId: a.collectionId } }
      : { ok: false, error: "a collection is needed" };
  }
  if (a.kind === "rights") {
    const r = parseRights(a.rights);
    return r.ok ? { ok: true, ids, action: { kind: "rights", rights: r.rights } } : r;
  }
  return { ok: false, error: "unknown action" };
}
