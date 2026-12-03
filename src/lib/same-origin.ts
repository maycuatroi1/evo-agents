import { rootDomainOf } from "./config";
import { ORG_HEADER, classifyHost, requestHost } from "./tenant/host";

/** A write reaches the BFF only from a page of the app itself: Origin must name the request's own host, and on an
 * organization's request (the middleware set ORG_HEADER) that host must be the organization's own subdomain, so a
 * page of one organization cannot write to another's. */
export function sameOrigin(req: Request): boolean {
  const origin = req.headers.get("origin");
  if (!origin) return false;
  const host = requestHost(req.headers);
  let from: string;
  try {
    from = new URL(origin).host.toLowerCase();
  } catch {
    return false;
  }
  if (!host || from !== host) return false;
  const org = req.headers.get(ORG_HEADER);
  if (!org) return true;
  try {
    const at = classifyHost(host, rootDomainOf(process.env.WORKSPACE_ROOT_DOMAIN ?? ""));
    return at.kind === "org" && at.slug === org;
  } catch {
    return false;
  }
}

export const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);
