import type { Route } from "next";

export type RepoInfo = { name: string; origin?: string | null; default_branch?: string | null };

export type EvidenceView =
  | { kind: "run"; runId: number; seq: number; href: Route }
  | { kind: "session"; session: string; field: string | null; index: number | null }
  | { kind: "transcript"; session: string; file: string; line: number }
  | { kind: "code"; repo: string; path: string; line: number | null; commit: string | null; url: string | null }
  | { kind: "memory"; memoryId: number; revision: number; agent: string | null; href: Route }
  | { kind: "other"; text: string };

export function webBase(origin: string | null | undefined): string | null {
  const scp = /^[\w.-]+@([\w.-]+):(.+?)(?:\.git)?\/?$/.exec(origin ?? "");
  if (scp) return `https://${scp[1]}/${scp[2]}`;
  try {
    const url = new URL(origin ?? "");
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    return `https://${url.host}${url.pathname.replace(/\.git\/?$/, "").replace(/\/+$/, "")}`;
  } catch {
    return null;
  }
}

export function codeUrl(origin: string | null | undefined, ref: string | null, path: string, line: number | null): string | null {
  const base = webBase(origin);
  if (!base || !ref) return null;
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  const blob = /gitlab/i.test(new URL(base).host) ? "-/blob" : "blob";
  return `${base}/${blob}/${encodeURIComponent(ref)}/${encoded}${line !== null ? `#L${line}` : ""}`;
}

export function digestEntry(digest: Record<string, unknown>, field: string | null, index: number | null): string | null {
  if (field === null || index === null) return null;
  const list = digest[field];
  if (!Array.isArray(list) || index < 0 || index >= list.length) return null;
  const entry: unknown = list[index];
  if (typeof entry === "string") return entry;
  return JSON.stringify(entry, null, 2);
}
