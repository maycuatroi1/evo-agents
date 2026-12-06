export type Forge = "github" | "gitlab";

export type RepoWeb = { url: string; forge: Forge | null };

const HOST = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;
const SEGMENT = /^[A-Za-z0-9._~-]+$/;
const STRANGE = /[\s\u0000-\u001f\u007f<>"'`\\{}|^]/;
const SCP = /^(?:[^@/:\s]+@)?([^@/:\s]+):(?!\/\/)(.+)$/;
const DOT_SEGMENT = /(?:^|[/:])(?:\.|%2e){1,2}(?:[/?#]|$)/i;
const COMMIT = /^[0-9a-f]{7,64}$/i;

function forgeOf(host: string, segments: readonly string[]): Forge | null {
  if (host === "github.com") return segments.length === 2 ? "github" : null;
  // As the Curator's links do (curator/model.ts, codeUrl): a host whose name says gitlab, gitlab.com or a company's.
  return /gitlab/.test(host) ? "gitlab" : null;
}

export function repoWeb(origin: string | null | undefined): RepoWeb | null {
  const text = origin?.trim() ?? "";
  if (!text || STRANGE.test(text) || DOT_SEGMENT.test(text)) return null;
  let scheme = "https";
  let host: string;
  let port = "";
  let path: string;
  const scp = text.includes("://") ? null : SCP.exec(text);
  if (scp) {
    host = scp[1];
    path = scp[2];
  } else {
    let url: URL;
    try {
      url = new URL(text);
    } catch {
      return null;
    }
    if (url.search || url.hash) return null;
    if (url.protocol === "https:" || url.protocol === "http:") {
      scheme = url.protocol.slice(0, -1);
      port = url.port ? `:${url.port}` : "";
    } else if (url.protocol !== "ssh:" && url.protocol !== "git+ssh:") {
      return null;
    }
    host = url.hostname;
    path = url.pathname;
  }
  host = host.toLowerCase();
  if (host === "www.github.com") host = "github.com";
  if (!HOST.test(host)) return null;
  const segments = path.replace(/^\/+|\/+$/g, "").replace(/\.git$/, "").split("/");
  if (segments.some((segment) => !SEGMENT.test(segment) || segment === "." || segment === "..")) return null;
  return { url: `${scheme}://${host}${port}/${segments.join("/")}`, forge: forgeOf(host, segments) };
}

function isBranchName(name: string): boolean {
  if (!name || name.startsWith("-") || name.startsWith("/") || name.endsWith("/") || name.endsWith(".")) return false;
  if (/[\s\u0000-\u001f\u007f~^:?*[\\]|\.\.|@\{|\/\/|\/\.|^\./.test(name)) return false;
  return !name.split("/").some((part) => part.endsWith(".lock"));
}

export function branchUrl(repo: RepoWeb | null, branch: string | null | undefined): string | null {
  if (!repo?.forge || !branch || !isBranchName(branch)) return null;
  const path = branch.split("/").map(encodeURIComponent).join("/");
  return `${repo.url}/${repo.forge === "gitlab" ? "-/tree" : "tree"}/${path}`;
}

export function commitUrl(repo: RepoWeb | null, sha: string | null | undefined): string | null {
  if (!repo?.forge || !sha || !COMMIT.test(sha)) return null;
  return `${repo.url}/${repo.forge === "gitlab" ? "-/commit" : "commit"}/${sha.toLowerCase()}`;
}

export function webUrl(text: string | null | undefined): string | null {
  const value = text?.trim() ?? "";
  if (!/^https?:\/\//i.test(value) || STRANGE.test(value)) return null;
  try {
    const url = new URL(value);
    return (url.protocol === "https:" || url.protocol === "http:") && url.hostname ? url.href : null;
  } catch {
    return null;
  }
}

export type TextPiece = { text: string; href: string | null };

const URL_IN_TEXT = /\bhttps?:\/\/[^\s<>"'`{}|\\^]+/gi;
const TRAILING = /[.,;:!?]$/;

function trimAddress(candidate: string): string {
  let value = candidate;
  for (;;) {
    if (TRAILING.test(value)) value = value.slice(0, -1);
    else if (value.endsWith(")") && count(value, "(") < count(value, ")")) value = value.slice(0, -1);
    else if (value.endsWith("]") && count(value, "[") < count(value, "]")) value = value.slice(0, -1);
    else return value;
  }
}

function count(text: string, char: string): number {
  return text.split(char).length - 1;
}

export function splitLinks(text: string): TextPiece[] {
  const pieces: TextPiece[] = [];
  let last = 0;
  for (const match of text.matchAll(URL_IN_TEXT)) {
    const address = trimAddress(match[0]);
    const href = webUrl(address);
    if (!href) continue;
    const start = match.index;
    if (start > last) pieces.push({ text: text.slice(last, start), href: null });
    pieces.push({ text: address, href });
    last = start + address.length;
  }
  if (last < text.length || pieces.length === 0) pieces.push({ text: text.slice(last), href: null });
  return pieces;
}
