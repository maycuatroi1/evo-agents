import { eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import type { Db } from "@/db/client";
import { members } from "@/db/schema";
import { config } from "../config";
import type { HubCall } from "../dlp";
import { HubError, hubFetch } from "../hub";
import type { CallResult } from "./service";

// What the connectors' API routes share: the hub as the caller, the caller's member row, and a call's answer as
// JSON, with the inspection's findings but never a key or the text the policy blocked.

export const hubAs = (token: string): HubCall => (path, init) => hubFetch(config().hubUrl, token, path, init);

export async function memberIdOf(db: Db, login: string): Promise<string | null> {
  const [me] = await db.select({ id: members.id }).from(members).where(eq(members.hubLogin, login));
  return me?.id ?? null;
}

export function callAnswer(out: CallResult): NextResponse {
  if (out.status === "blocked") {
    return NextResponse.json({ status: "blocked", error: "blocked by the DLP policy", inspection: { mode: out.inspection.mode, findings: out.inspection.findings } }, { status: 422 });
  }
  if (out.status === "refused") {
    return NextResponse.json({ status: "refused", error: out.message, skipped: out.skipped }, { status: 409 });
  }
  const { inspection, ...rest } = out;
  return NextResponse.json({ ...rest, inspection: { mode: inspection.mode, findings: inspection.findings } }, { status: out.status === "pending" ? 202 : 200 });
}

export function failure(e: unknown): NextResponse {
  const status = e instanceof HubError ? e.status : 0;
  const message = e instanceof Error ? e.message.slice(0, 200) : "the call failed";
  return NextResponse.json({ error: message, hub_status: status || undefined }, { status: 502 });
}
