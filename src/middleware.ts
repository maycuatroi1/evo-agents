import { NextResponse, type NextRequest } from "next/server";
import { rootDomainOf } from "@/lib/config";
import { directory } from "@/lib/tenant/directory";
import { ORG_HEADER, requestHost, routeRequest } from "@/lib/tenant/host";

// Every request is first placed under an organization from its host, before any route or page runs: <org>.<root>
// gets the organization's slug in ORG_HEADER (whatever the client sent under that name is dropped), the root domain
// gets none and only its own pages, and an unknown, suspended or unverified organization gets a 404 read from the
// control plane alone. Runs on Node, since the control plane is a Postgres database.

export const config = {
  runtime: "nodejs",
  matcher: ["/((?!_next/static|_next/image).*)"],
};

const notFound = () => new NextResponse("Not found", { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } });

export async function middleware(req: NextRequest) {
  let root: string;
  try {
    root = rootDomainOf(process.env.WORKSPACE_ROOT_DOMAIN ?? "");
  } catch {
    return new NextResponse("WORKSPACE_ROOT_DOMAIN is not set", { status: 503 });
  }
  const headers = new Headers(req.headers);
  headers.delete(ORG_HEADER);
  let routing;
  try {
    routing = await routeRequest(requestHost(req.headers), req.nextUrl.pathname, root, async (slug) => (await (await directory()).bySlug(slug))?.status ?? null);
  } catch {
    // The control plane cannot be read: nothing can be placed, and nothing falls back to a default organization.
    return new NextResponse("Service unavailable", { status: 503 });
  }
  if (routing.action === "not-found") return notFound();
  if (routing.action === "org") headers.set(ORG_HEADER, routing.slug);
  if (routing.action === "platform" && routing.rewrite) {
    const url = req.nextUrl.clone();
    url.pathname = routing.rewrite;
    return NextResponse.rewrite(url, { request: { headers } });
  }
  return NextResponse.next({ request: { headers } });
}
