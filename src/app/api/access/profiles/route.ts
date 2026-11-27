import { NextResponse } from "next/server";
import { eq } from "drizzle-orm";
import { db } from "@/db/client";
import { members } from "@/db/schema";
import { guardWorkspaceAdmin } from "@/lib/access/guard";
import { bad, body } from "@/lib/access/http";
import { isPermission, isWorkspaceRole, type Level } from "@/lib/access/model";
import { loadSettings, setSetting } from "@/lib/access/store";

// The Permission profiles tab: the switches set at the account, role and user levels.
export async function GET(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  return NextResponse.json({ settings: await loadSettings(db()) }, { headers: { "Cache-Control": "no-store" } });
}

// Set one switch, or clear it with `allowed: null` so the level inherits again.
export async function PUT(req: Request) {
  const guard = await guardWorkspaceAdmin(req);
  if (!guard.ok) return guard.response;
  const b = await body(req);
  const level = b?.level as Level;
  const subject = typeof b?.subject === "string" ? b.subject : "";
  const allowed = b?.allowed;
  if (!isPermission(b?.permission) || !(allowed === null || typeof allowed === "boolean")) return bad("permission and allowed are required");
  const d = db();
  let label: string;
  if (level === "account" && subject === "") {
    label = "Account default";
  } else if (level === "role" && isWorkspaceRole(subject)) {
    label = `Role ${subject}`;
  } else if (level === "user" && /^[0-9a-f-]{36}$/.test(subject)) {
    const [m] = await d.select({ name: members.displayName }).from(members).where(eq(members.id, subject));
    if (!m) return bad("no such member", 404);
    label = m.name;
  } else {
    return bad("level and subject do not match");
  }
  await setSetting(d, guard.actor, { level, subject, permission: b.permission, allowed }, label);
  return NextResponse.json({ settings: await loadSettings(d) });
}
