import { NextResponse } from "next/server";
import { authFor } from "@/lib/auth/instance";
import { orgBaseUrl } from "@/lib/auth/keys";
import { config } from "@/lib/config";
import { rootOnly } from "@/lib/platform/http";
import { SignupError, verifySignup } from "@/lib/platform/signup";
import { directory } from "@/lib/tenant/directory";
import { provisionDeps } from "@/lib/tenant/provision-env";

// Verify a sign-up's address (root domain only): provision the organization and make the person its first admin. The
// link's page posts the token here, so a mail scanner that opens the link provisions nothing.
export async function POST(req: Request) {
  const refused = rootOnly(req, { write: true });
  if (refused) return refused;
  const b = (await req.json().catch(() => null)) as { token?: unknown } | null;
  if (typeof b?.token !== "string" || !b.token) return NextResponse.json({ error: "token is required" }, { status: 400 });
  try {
    const dir = await directory();
    const out = await verifySignup({ provision: provisionDeps(), auth: authFor, forget: (slug) => dir.forget(slug) }, b.token);
    return NextResponse.json({ ...out, url: `${orgBaseUrl({ slug: out.slug }, config())}/sign-in` });
  } catch (e) {
    if (e instanceof SignupError) return NextResponse.json({ error: e.message, code: e.code }, { status: e.status });
    throw e;
  }
}
