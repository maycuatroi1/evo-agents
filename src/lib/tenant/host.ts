// Which organization a request is for, from its Host alone: <org>.<root domain> is the organization's workspace,
// the root domain itself serves sign-up, the organization-name entry and the platform console, and any other host
// is nobody's. A private installation (WORKSPACE_SINGLE_ORG=<slug>, inside a customer's network) serves that one
// organization on the root domain itself, and has no sign-up, organization-name entry or platform console. Nothing
// here reaches a database: the middleware and the tests use it.

/** An organization's slug, under the hub's rule for app names, since its hub app is named after it. */
export const SLUG = /^[a-z][a-z0-9-]{1,35}$/;

/** The request header the middleware sets to the organization it resolved, after removing whatever the client sent
 * under that name. Only code behind the middleware reads it. */
export const ORG_HEADER = "x-cw-org";

/** Paths only the root domain serves; on an organization's host they are 404. */
export const ROOT_ONLY = ["/start", "/signup", "/platform", "/api/platform"] as const;

/** Paths both kinds of host serve: the framework's assets and the health check. */
const SHARED = ["/_next/", "/api/health", "/favicon.ico", "/robots.txt"] as const;

/** Paths any host serves, the app's internal address too: the container's health check, and the render service's
 * signed callback, which names its organization in the job's id (src/lib/render/jobs.ts). */
const ANY_HOST = ["/api/health", "/api/render/callback"] as const;

const under = (path: string, prefix: string) => path === prefix || path.startsWith(prefix.endsWith("/") ? prefix : `${prefix}/`);

/** The one organization of a private installation (WORKSPACE_SINGLE_ORG), or null on the SaaS. A value that is not a
 * slug is refused rather than ignored: the installation would otherwise open its sign-up and console. */
export function singleOrgOf(env: Record<string, string | undefined> = process.env): string | null {
  const raw = env.WORKSPACE_SINGLE_ORG?.trim();
  if (!raw) return null;
  if (!SLUG.test(raw)) throw new Error("WORKSPACE_SINGLE_ORG is not an organization's slug");
  return raw;
}

/** The host a request names (X-Forwarded-Host behind a proxy, else Host), lower case. */
export function requestHost(headers: Headers): string {
  return (headers.get("x-forwarded-host")?.split(",")[0] ?? headers.get("host") ?? "").trim().toLowerCase();
}

/** The host name without its port. */
export function hostName(host: string): string {
  return host.replace(/:\d+$/, "").replace(/\.$/, "");
}

export type HostKind = { kind: "root" } | { kind: "org"; slug: string } | { kind: "none" };

/** What a host is under the root domain: the root itself, one organization's subdomain, or nothing. In a private
 * installation (`single`) the root domain is its organization's, and nothing else is anyone's. */
export function classifyHost(host: string, rootDomain: string, single: string | null = singleOrgOf()): HostKind {
  const name = hostName(host.toLowerCase());
  if (!name) return { kind: "none" };
  if (single) return name === rootDomain ? { kind: "org", slug: single } : { kind: "none" };
  if (name === rootDomain) return { kind: "root" };
  const suffix = `.${rootDomain}`;
  if (!name.endsWith(suffix)) return { kind: "none" };
  const slug = name.slice(0, -suffix.length);
  return SLUG.test(slug) ? { kind: "org", slug } : { kind: "none" };
}

/** The host name of an organization's workspace: the root domain itself in a private installation. */
export function orgHost(slug: string, rootDomain: string, single: string | null = singleOrgOf()): string {
  return single === slug ? rootDomain : `${slug}.${rootDomain}`;
}

/** Where an organization's workspace is, on the scheme and port the root domain was reached on. */
export function workspaceUrl(slug: string, rootDomain: string, reachedOn: string, scheme: "http" | "https"): string {
  const port = /:(\d+)$/.exec(reachedOn)?.[1];
  return `${scheme}://${orgHost(slug, rootDomain)}${port ? `:${port}` : ""}/`;
}

export type OrgStatus = "pending_verification" | "pending_approval" | "active" | "suspended";
export const ORG_STATUSES: readonly OrgStatus[] = ["pending_verification", "pending_approval", "active", "suspended"];

/** The statuses whose subdomain answers: an organization waiting for the platform's approval works without AI, one
 * still verifying its email has nothing to serve yet, a suspended one is closed. */
export const SERVED: readonly OrgStatus[] = ["pending_approval", "active"];

export type Routing =
  /** No organization: the root domain's own pages, or a path any host serves. */
  | { action: "platform"; rewrite?: string }
  | { action: "org"; slug: string }
  | { action: "not-found" };

/** The middleware's decision for a request. `statusOf` reads the organization's status from the control plane and
 * is asked only for a well-formed slug; no organization's database is reached. */
export async function routeRequest(
  host: string,
  path: string,
  rootDomain: string,
  statusOf: (slug: string) => Promise<OrgStatus | null>,
  single: string | null = singleOrgOf(),
): Promise<Routing> {
  const at = classifyHost(host, rootDomain, single);
  if (at.kind === "none") return ANY_HOST.some((p) => under(path, p)) ? { action: "platform" } : { action: "not-found" };
  if (at.kind === "root") {
    if (path === "/") return { action: "platform", rewrite: "/start" };
    return SHARED.some((p) => under(path, p)) || ROOT_ONLY.some((p) => under(path, p)) ? { action: "platform" } : { action: "not-found" };
  }
  if (ROOT_ONLY.some((p) => under(path, p))) return { action: "not-found" };
  const status = await statusOf(at.slug);
  return status && SERVED.includes(status) ? { action: "org", slug: at.slug } : { action: "not-found" };
}
