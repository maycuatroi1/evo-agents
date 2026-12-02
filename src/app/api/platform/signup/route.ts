import { NextResponse } from "next/server";
import { config } from "@/lib/config";
import { mailer } from "@/lib/mail";
import { rootOnly, rootUrl, platformControl } from "@/lib/platform/http";
import { clientIp } from "@/lib/platform/rate-limit";
import { SignupError, startSignup } from "@/lib/platform/signup";

// Sign an organization up (root domain only): hold its slug and mail the link that verifies the address.
export async function POST(req: Request) {
  const refused = rootOnly(req, { write: true });
  if (refused) return refused;
  const b = (await req.json().catch(() => null)) as Record<string, unknown> | null;
  const str = (k: string) => (typeof b?.[k] === "string" ? (b[k] as string) : "");
  try {
    const { control } = platformControl();
    const out = await startSignup(
      { control, sendMail: mailer(config().mail, "Creative Workspace"), rootUrl: rootUrl() },
      { name: str("name"), slug: str("slug"), email: str("email"), password: str("password"), adminName: str("adminName") },
      clientIp(req),
    );
    return NextResponse.json(out, { status: 202 });
  } catch (e) {
    if (e instanceof SignupError) return NextResponse.json({ error: e.message, code: e.code }, { status: e.status });
    throw e;
  }
}
