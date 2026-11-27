import { execFile } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { promisify } from "node:util";
import { ArchiveError, MAX_PACKAGE, readTar, type RawFile } from "./archive";

// A Git source of skills, pinned: an https URL of a host on the allowlist (SKILL_GIT_HOSTS, comma separated; GitHub,
// GitLab and Codeberg when unset) and a tag or a full commit, never a branch, so what was reviewed is what runs. The
// git CLI reads it with no prompt, no credential, no hook and no redirect, one commit deep, and its tree is read as a
// tar: nothing of it is checked out or run.

const exec = promisify(execFile);

export interface Pinned {
  ref: string;
  commit: string;
  kind: "tag" | "commit";
}

export interface GitFetcher {
  /** The commit a tag or a commit names on the remote. */
  resolve(url: string, ref: string): Promise<Pinned>;
  /** The files of the commit's tree. */
  files(url: string, pinned: Pinned): Promise<RawFile[]>;
  /** The remote's tags with their commits. */
  tags(url: string): Promise<{ tag: string; commit: string }[]>;
}

export class SourceError extends Error {}

export const allowedHosts = () =>
  (process.env.SKILL_GIT_HOSTS ?? "github.com,gitlab.com,codeberg.org")
    .split(",")
    .map((h) => h.trim().toLowerCase())
    .filter(Boolean);

/** The URL as it is fetched, or why it cannot be. */
export function checkUrl(raw: string): { url: string } | { error: string } {
  let u: URL;
  try {
    u = new URL(raw.trim());
  } catch {
    return { error: "not a URL" };
  }
  if (u.protocol !== "https:") return { error: "only https Git URLs are taken" };
  if (u.username || u.password) return { error: "a Git URL carries no credential" };
  if (u.search || u.hash) return { error: "a Git URL has no query or fragment" };
  if (u.port && u.port !== "443") return { error: "a Git URL uses the https port" };
  const host = u.hostname.toLowerCase();
  if (!allowedHosts().includes(host)) return { error: `${host} is not on the allowed Git hosts (${allowedHosts().join(", ")})` };
  if (!/^\/[A-Za-z0-9._~/-]+$/.test(u.pathname) || u.pathname.includes("..")) return { error: "the repository path holds characters a Git URL does not" };
  return { url: `https://${host}${u.pathname.replace(/\/+$/, "")}` };
}

/** A ref a source may pin: a tag name or a full 40-character commit. */
export function checkRef(ref: string): string | null {
  const r = ref.trim();
  if (/^[0-9a-f]{40}$/.test(r)) return null;
  if (!/^[A-Za-z0-9][A-Za-z0-9._/+-]{0,99}$/.test(r) || r.includes("..") || r.endsWith(".lock") || r.endsWith("/")) return "not a tag name or a full commit";
  return null;
}

/** Semantic order of tags, a leading v aside; tags that are not versions sort first. */
export function compareTags(a: string, b: string): number {
  const parse = (t: string) => /^v?(\d+)\.(\d+)(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?$/.exec(t);
  const x = parse(a);
  const y = parse(b);
  if (!x || !y) return x ? 1 : y ? -1 : a.localeCompare(b);
  for (let i = 1; i <= 3; i++) {
    const d = Number(x[i] ?? 0) - Number(y[i] ?? 0);
    if (d) return d;
  }
  if (x[4] && !y[4]) return -1;
  if (!x[4] && y[4]) return 1;
  return (x[4] ?? "").localeCompare(y[4] ?? "");
}

/** The newest version tag above `current`, a release only (no pre-release), or null. */
export function newerTag(current: string, tags: { tag: string; commit: string }[]): { tag: string; commit: string } | null {
  const releases = tags.filter((t) => /^v?\d+\.\d+(\.\d+)?$/.test(t.tag) && compareTags(t.tag, current) > 0);
  return releases.sort((a, b) => compareTags(b.tag, a.tag))[0] ?? null;
}

const GIT_ENV = (home: string): NodeJS.ProcessEnv => ({
  PATH: process.env.PATH ?? "/usr/bin:/bin",
  HOME: home,
  GIT_TERMINAL_PROMPT: "0",
  GIT_CONFIG_NOSYSTEM: "1",
  GIT_CONFIG_GLOBAL: "/dev/null",
  GIT_ASKPASS: "/bin/false",
  NODE_ENV: process.env.NODE_ENV,
  ...(process.env.HTTPS_PROXY ? { HTTPS_PROXY: process.env.HTTPS_PROXY } : {}),
});
const SAFE = ["-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-c", "http.followRedirects=false", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper="];

async function git(home: string, args: string[], cwd?: string, binary = false) {
  try {
    const out = await exec("git", [...SAFE, ...args], { cwd, env: GIT_ENV(home), timeout: 60_000, maxBuffer: MAX_PACKAGE * 4, encoding: binary ? "buffer" : "utf8" });
    return out.stdout as unknown as string | Buffer;
  } catch (e) {
    const err = e as { code?: string; stderr?: Buffer | string };
    if (err.code === "ENOENT") throw new SourceError("git is not installed on this server: upload the package instead");
    const why = String(err.stderr ?? "").split("\n").find((l) => l.startsWith("fatal:") || l.startsWith("error:"));
    throw new SourceError(why ? why.replace(/https:\/\/\S+/g, "the remote") : "git could not read the remote");
  }
}

async function scratch<T>(fn: (dir: string) => Promise<T>): Promise<T> {
  const dir = await mkdtemp(path.join(tmpdir(), "skill-src-"));
  try {
    return await fn(dir);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

function lsRemote(text: string) {
  return text
    .split("\n")
    .map((l) => l.split("\t"))
    .filter((p) => p.length === 2 && /^[0-9a-f]{40}$/.test(p[0]!))
    .map(([commit, ref]) => ({ commit: commit!, ref: ref! }));
}

/** The commit each tag names, an annotated tag's peeled one in place of its own. */
export function tagsOf(lsRemoteText: string): { tag: string; commit: string }[] {
  const byTag = new Map<string, string>();
  for (const { commit, ref } of lsRemote(lsRemoteText)) {
    if (!ref.startsWith("refs/tags/")) continue;
    const peeled = ref.endsWith("^{}");
    const tag = ref.slice("refs/tags/".length).replace(/\^\{\}$/, "");
    if (peeled || !byTag.has(tag)) byTag.set(tag, commit);
  }
  return [...byTag].map(([tag, commit]) => ({ tag, commit }));
}

export const cliGit: GitFetcher = {
  async resolve(url, ref) {
    if (/^[0-9a-f]{40}$/.test(ref)) return { ref, commit: ref, kind: "commit" };
    const tags = await this.tags(url);
    const hit = tags.find((t) => t.tag === ref);
    if (!hit) throw new SourceError(`the remote has no tag ${ref}: pin a tag or a full commit, never a branch`);
    return { ref, commit: hit.commit, kind: "tag" };
  },
  async files(url, pinned) {
    return scratch(async (dir) => {
      await git(dir, ["init", "-q", "--bare", dir]);
      const want = pinned.kind === "tag" ? `refs/tags/${pinned.ref}` : pinned.commit;
      await git(dir, ["fetch", "-q", "--depth", "1", "--no-tags", url, want], dir);
      const head = String(await git(dir, ["rev-parse", "FETCH_HEAD^{commit}"], dir)).trim();
      if (head !== pinned.commit) throw new SourceError(`the remote's ${pinned.ref} moved to another commit since it was pinned`);
      const tar = (await git(dir, ["archive", "--format=tar", head], dir, true)) as Buffer;
      try {
        return readTar(tar, { skipLinks: true });
      } catch (e) {
        throw new SourceError(e instanceof ArchiveError ? e.message : "the commit could not be read");
      }
    });
  },
  async tags(url) {
    return scratch(async (dir) => tagsOf(String(await git(dir, ["ls-remote", "--tags", url]))));
  },
};

/** The fetcher the routes use: the git CLI, swapped in tests. */
export const sources: { git: GitFetcher } = { git: cliGit };
