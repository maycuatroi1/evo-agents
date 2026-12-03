import { NextResponse } from "next/server";
import { authFor } from "@/lib/auth/instance";
import { NoOrgContextError } from "@/lib/tenant/context";
import { currentOrg } from "@/lib/tenant/request";

// Better Auth's routes (sign-in, verification, password reset, password change, TOTP), served by the organization of
// the request's host on its own instance. The root domain has none.

async function handle(req: Request): Promise<Response> {
  try {
    return await authFor(await currentOrg()).handler(req);
  } catch (e) {
    if (e instanceof NoOrgContextError) return NextResponse.json({ error: "not found" }, { status: 404 });
    throw e;
  }
}

export const GET = handle;
export const POST = handle;
