import { NextResponse } from "next/server";
import { AccessError } from "./store";

// The access routes' shared answers: a refusal of the store keeps its status, a body that is not JSON is a 400.

export async function body(req: Request): Promise<Record<string, unknown> | null> {
  try {
    const b: unknown = await req.json();
    return b && typeof b === "object" && !Array.isArray(b) ? (b as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

export function bad(error: string, status = 400): NextResponse {
  return NextResponse.json({ error }, { status });
}

export function refused(e: unknown): NextResponse {
  if (e instanceof AccessError) return bad(e.message, e.status);
  throw e;
}

export function str(v: unknown, max = 200): string | null {
  return typeof v === "string" && v.trim() && v.trim().length <= max ? v.trim() : null;
}

/** A hub login: what the hub accepts in a grant path. */
export function login(v: unknown): string | null {
  const s = str(v, 64);
  return s && /^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(s) ? s : null;
}
