// The Drive, the parts with no database or network: the sources an import reads, the scope and credential each
// takes, what a file previews as, and what one pass of an import copies. An import is one way and read only: it lists
// and reads its source, never writes, moves or deletes there, and a file it copied is read only here.

export const PROVIDERS = ["sharepoint", "gdrive", "s3"] as const;
export type DriveProvider = (typeof PROVIDERS)[number];

export type DriveScope =
  | { provider: "sharepoint"; tenant: string; siteId: string; driveId: string; path: string }
  | { provider: "gdrive"; folderId: string; sharedDriveId: string | null }
  | { provider: "s3"; bucket: string; prefix: string; region: string; endpoint: string | null };

/** The credential fields each source needs; they are sealed by the connectors' vault and never sent back. */
export const CREDENTIAL_FIELDS: Record<DriveProvider, readonly string[]> = {
  sharepoint: ["clientId", "clientSecret"],
  gdrive: ["clientId", "clientSecret", "refreshToken"],
  s3: ["accessKeyId", "secretAccessKey"],
};

/** The largest file one pass copies; a larger one is listed as skipped with the reason. */
export const MAX_IMPORT_FILE = 5 * 1024 ** 3;
/** The most files one pass copies; the next pass continues. */
export const MAX_IMPORT_FILES = 500;

const str = (v: unknown, max = 400) => (typeof v === "string" ? v.trim().slice(0, max) : "");

export function parseScope(provider: unknown, v: unknown): { ok: true; scope: DriveScope } | { ok: false; error: string } {
  const o = (v && typeof v === "object" ? v : {}) as Record<string, unknown>;
  if (provider === "sharepoint") {
    const tenant = str(o.tenant, 100);
    const siteId = str(o.siteId);
    const driveId = str(o.driveId);
    if (!/^[A-Za-z0-9.-]+$/.test(tenant) || !siteId || !driveId) return { ok: false, error: "a SharePoint import needs the tenant, the site and the library" };
    return { ok: true, scope: { provider, tenant, siteId, driveId, path: cleanPath(str(o.path)) } };
  }
  if (provider === "gdrive") {
    const folderId = str(o.folderId, 200);
    if (!/^[A-Za-z0-9_-]+$/.test(folderId)) return { ok: false, error: "a Google Drive import needs the folder id" };
    const shared = str(o.sharedDriveId, 200);
    return { ok: true, scope: { provider, folderId, sharedDriveId: /^[A-Za-z0-9_-]+$/.test(shared) ? shared : null } };
  }
  if (provider === "s3") {
    const bucket = str(o.bucket, 63);
    const region = str(o.region, 40) || "us-east-1";
    if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(bucket)) return { ok: false, error: "an S3 import needs a valid bucket name" };
    if (!/^[a-z0-9-]+$/.test(region)) return { ok: false, error: "the S3 region is not valid" };
    const endpoint = str(o.endpoint, 200);
    if (endpoint && !/^https:\/\/[A-Za-z0-9.-]+(:\d+)?\/?$/.test(endpoint)) return { ok: false, error: "the S3 endpoint must be an https origin" };
    const prefix = cleanPath(str(o.prefix));
    return { ok: true, scope: { provider, bucket, prefix: prefix ? `${prefix}/` : "", region, endpoint: endpoint || null } };
  }
  return { ok: false, error: "the source is SharePoint, Google Drive or S3" };
}

export function parseCredential(provider: DriveProvider, v: unknown): { ok: true; fields: Record<string, string> } | { ok: false; error: string } {
  const o = (v && typeof v === "object" ? v : {}) as Record<string, unknown>;
  const fields: Record<string, string> = {};
  for (const k of CREDENTIAL_FIELDS[provider]) {
    const val = typeof o[k] === "string" ? (o[k] as string).trim() : "";
    if (!val || val.length > 4096) return { ok: false, error: `the credential needs ${k}` };
    fields[k] = val;
  }
  return { ok: true, fields };
}

/** A source path without leading, trailing or doubled slashes, and without dot segments. */
export function cleanPath(p: string): string {
  return p
    .split("/")
    .map((s) => s.trim())
    .filter((s) => s && s !== "." && s !== "..")
    .join("/");
}

/** Where a scope reads, as the board shows it. */
export function scopeLabel(s: DriveScope): string {
  if (s.provider === "sharepoint") return `${s.tenant} / ${s.path || "library root"}`;
  if (s.provider === "gdrive") return `folder ${s.folderId}`;
  return `s3://${s.bucket}/${s.prefix}`;
}

export type PreviewKind = "image" | "video" | "pdf" | "none";

export function previewKind(contentType: string, name = ""): PreviewKind {
  const t = contentType.toLowerCase();
  if (t === "application/pdf" || /\.pdf$/i.test(name)) return "pdf";
  // SVG can carry script: it is downloaded, never previewed inline.
  if (t.startsWith("image/") && t !== "image/svg+xml") return "image";
  if (t.startsWith("video/")) return "video";
  return "none";
}

/** A content type from a file name, for sources that do not give one. */
export function typeOf(name: string): string {
  const ext = name.toLowerCase().split(".").pop() ?? "";
  const known: Record<string, string> = {
    png: "image/png",
    jpg: "image/jpeg",
    jpeg: "image/jpeg",
    webp: "image/webp",
    gif: "image/gif",
    svg: "image/svg+xml",
    mp4: "video/mp4",
    mov: "video/quicktime",
    webm: "video/webm",
    pdf: "application/pdf",
    psd: "image/vnd.adobe.photoshop",
    ai: "application/postscript",
    zip: "application/zip",
    docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  };
  return known[ext] ?? "application/octet-stream";
}

/** A folder or file name as kept: no slashes or control characters, at most 200 characters. */
export function cleanName(raw: string): string | null {
  // eslint-disable-next-line no-control-regex
  const n = raw.replace(/[\u0000-\u001f\u007f/\\]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 200);
  return n && n !== "." && n !== ".." ? n : null;
}

// One pass of an import.

/** A file as a source lists it. `tag` changes when its content does: an ETag, a cTag, a md5 or a modified time. */
export interface SourceItem {
  id: string;
  path: string;
  name: string;
  size: number;
  tag: string;
  contentType: string;
  /** A file with no bytes of its own (a Google Docs file), read as an export to PDF. */
  exported?: boolean;
}

export interface Known {
  externalId: string;
  externalTag: string | null;
}

export interface ImportPlan {
  /** New in the source: a new read-only file. */
  add: SourceItem[];
  /** Changed in the source: a new version of the file. */
  update: SourceItem[];
  unchanged: number;
  /** Too large or past the pass limit, with why. */
  skipped: { item: SourceItem; reason: string }[];
  /** Copied before and no longer in the source: marked removed here, never deleted. Only from a complete listing. */
  removed: string[];
}

/** What one pass copies. A file removed from the source stays here as it was copied: an import never deletes. It is
 * listed in `removed`, to be marked so and left out of the agents' prompts, only when `complete` says the listing
 * held every file of the source: a listing cut at its limit says nothing of the files past it. */
export function planImport(listed: readonly SourceItem[], known: readonly Known[], limit = MAX_IMPORT_FILES, complete = false): ImportPlan {
  const tags = new Map(known.map((k) => [k.externalId, k.externalTag]));
  const seen = new Set(listed.map((i) => i.id));
  const plan: ImportPlan = { add: [], update: [], unchanged: 0, skipped: [], removed: complete ? known.map((k) => k.externalId).filter((id) => !seen.has(id)) : [] };
  for (const item of listed) {
    const had = tags.has(item.id);
    if (had && tags.get(item.id) === item.tag) {
      plan.unchanged++;
      continue;
    }
    if (item.size > MAX_IMPORT_FILE) {
      plan.skipped.push({ item, reason: "larger than 5 GB" });
      continue;
    }
    if (plan.add.length + plan.update.length >= limit) {
      plan.skipped.push({ item, reason: "left for the next pass" });
      continue;
    }
    (had ? plan.update : plan.add).push(item);
  }
  return plan;
}

/** Whether an import is due: never synced, or synced longer ago than its schedule. */
export function due(lastSyncAt: Date | null, everyHours: number, now = new Date()): boolean {
  return !lastSyncAt || now.getTime() - lastSyncAt.getTime() >= everyHours * 3_600_000;
}

/** Bytes as the board shows them. */
export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}
