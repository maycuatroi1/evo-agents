import { NextResponse } from "next/server";
import { db } from "@/db/client";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body } from "@/lib/access/http";
import { mfaRequired, setMfaRequired } from "@/lib/auth/resolve";

// The organization's MFA policy: when required, every member who signs in with a password sets up TOTP before the
// workspace opens to them. An admin alone reads or changes it, and each change is in the audit log.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ required: await mfaRequired(db()) }, { headers: { "Cache-Control": "no-store" } });
}

export async function PUT(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  if (typeof b?.required !== "boolean") return bad("required must be true or false");
  await setMfaRequired(db(), guard.actor, b.required);
  return NextResponse.json({ required: b.required });
}
