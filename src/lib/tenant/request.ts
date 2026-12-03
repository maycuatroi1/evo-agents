import { headers } from "next/headers";
import { enteredOrg, NoOrgContextError, type Org } from "./context";
import { directory, servedOrg } from "./directory";
import { ORG_HEADER } from "./host";

// The organization of the request being served, read back from the header the middleware set after resolving the
// host (src/middleware.ts). On the root domain the header is absent and there is no organization.

/** Whether an error is Next's "called outside a request scope". Any other error from headers() is Next's own signal
 * (a static render bailing out to dynamic) and goes through untouched. */
function outsideRequest(e: unknown): boolean {
  return e instanceof Error && /outside a request scope/.test(e.message);
}

/** The pending organization of the current request. Throws at once, before anything is awaited, outside both an
 * organization entered with runInOrg and a request; rejects on a request without one (the root domain). */
export function pendingRequestOrg(): Promise<Org> {
  let h: ReturnType<typeof headers>;
  try {
    h = headers();
  } catch (e) {
    if (outsideRequest(e)) throw new NoOrgContextError();
    throw e;
  }
  const org = h.then(async (hs) => {
    const slug = hs.get(ORG_HEADER);
    const found = slug ? await servedOrg(await directory(), slug) : null;
    if (!found) throw new NoOrgContextError();
    return found;
  });
  // A db() that is never queried must not leave a rejection unhandled.
  org.catch(() => undefined);
  return org;
}

/** The organization this code runs for: the one entered with runInOrg, else the request's. */
export async function currentOrg(): Promise<Org> {
  return enteredOrg() ?? pendingRequestOrg();
}

/** The organization's slug, or null on the root domain and outside any request: never throws. */
export async function currentOrgSlug(): Promise<string | null> {
  const entered = enteredOrg();
  if (entered) return entered.slug;
  try {
    return (await headers()).get(ORG_HEADER);
  } catch (e) {
    if (outsideRequest(e)) return null;
    throw e;
  }
}
