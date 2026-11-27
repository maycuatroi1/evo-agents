import { and, eq } from "drizzle-orm";
import { NextResponse } from "next/server";
import { z } from "zod";
import { atLeast, ROLE_RANK, type Role } from "@/db/access";
import { db } from "@/db/client";
import { members, spaceMembers } from "@/db/schema";
import { syncAfter } from "@/lib/access/run-sync";
import { guardSpace } from "@/lib/guard";
import { setChatMember, type Follow } from "@/lib/kg/audience";
import { forgetProject } from "@/lib/kg/client";
import { opsIdentity } from "@/lib/kg/ops";
import { graphSpace } from "@/lib/kg/store";

type Ctx = { params: Promise<{ slug: string; login: string }> };

const LOGIN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const Input = z.object({
  role: z.enum(Object.keys(ROLE_RANK) as [Role, ...Role[]]).default("member"),
  displayName: z.string().trim().min(1).max(120).optional(),
});

/** The space's audience chat follows its members: whoever joins or leaves the space joins or leaves the chat, so the
 * graph's nodes of the space open or close to them. The change is made by the workspace's ops identity, the chat's
 * creator (only the creator takes others out). `chat` says what the hub did: `not-revoked` when a removal did not
 * happen (no ops identity, or a chat the ops identity did not make), and the next `pnpm kg:sync` fixes the chat. */
async function follow(slug: string, login: string, present: boolean): Promise<Follow> {
  const space = await graphSpace(db(), slug);
  if (!space?.chatId) return "no-chat";
  const ops = await opsIdentity().catch(() => null);
  const state = await setChatMember(ops, space.chatId, login, present);
  if (space.hubProject) forgetProject(space.hubProject);
  return state;
}

/** The role `login` holds in the space, if any. */
async function roleOf(spaceId: string, login: string): Promise<Role | null> {
  const [row] = await db()
    .select({ role: spaceMembers.role })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .where(and(eq(spaceMembers.spaceId, spaceId), eq(members.hubLogin, login)));
  return row?.role ?? null;
}

/** Add a person to the space, or change their role: the Creative Director and the CMO, up to their own role. */
export async function PUT(req: Request, ctx: Ctx) {
  const { slug, login } = await ctx.params;
  const guard = await guardSpace(req, slug, "creative_director");
  if (!guard.ok) return guard.response;
  if (!LOGIN.test(login)) return NextResponse.json({ error: "bad login" }, { status: 400 });
  const parsed = Input.safeParse(await req.json().catch(() => ({})));
  if (!parsed.success) return NextResponse.json({ error: parsed.error.issues[0]?.message ?? "bad request" }, { status: 400 });
  if (!atLeast(guard.role, parsed.data.role)) return NextResponse.json({ error: "you cannot give a role above yours" }, { status: 403 });
  const space = await graphSpace(db(), slug);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  const held = await roleOf(space.id, login);
  if (held && !atLeast(guard.role, held)) return NextResponse.json({ error: "they hold a role above yours" }, { status: 403 });
  const [member] = await db()
    .insert(members)
    .values({ hubLogin: login, displayName: parsed.data.displayName ?? login })
    .onConflictDoUpdate({ target: members.hubLogin, set: { hubLogin: login } })
    .returning({ id: members.id });
  await db()
    .insert(spaceMembers)
    .values({ spaceId: space.id, memberId: member!.id, role: parsed.data.role })
    .onConflictDoUpdate({ target: [spaceMembers.spaceId, spaceMembers.memberId], set: { role: parsed.data.role, viaSso: false } });
  return NextResponse.json({ ok: true, chat: await follow(slug, login, true), sync: await syncAfter(db(), { login: guard.session.login, name: guard.session.name ?? guard.session.login }) });
}

/** Remove a person from the space. */
export async function DELETE(req: Request, ctx: Ctx) {
  const { slug, login } = await ctx.params;
  const guard = await guardSpace(req, slug, "creative_director");
  if (!guard.ok) return guard.response;
  if (!LOGIN.test(login)) return NextResponse.json({ error: "bad login" }, { status: 400 });
  const space = await graphSpace(db(), slug);
  if (!space) return NextResponse.json({ error: "no such space" }, { status: 404 });
  const held = await roleOf(space.id, login);
  if (held && !atLeast(guard.role, held)) return NextResponse.json({ error: "they hold a role above yours" }, { status: 403 });
  const [member] = await db().select({ id: members.id }).from(members).where(eq(members.hubLogin, login));
  if (!member) return NextResponse.json({ error: "not a member" }, { status: 404 });
  const gone = await db()
    .delete(spaceMembers)
    .where(and(eq(spaceMembers.spaceId, space.id), eq(spaceMembers.memberId, member.id)))
    .returning({ id: spaceMembers.memberId });
  if (!gone.length) return NextResponse.json({ error: "not a member" }, { status: 404 });
  const chat = await follow(slug, login, false);
  const sync = await syncAfter(db(), { login: guard.session.login, name: guard.session.name ?? guard.session.login });
  // Out of the space but still in its audience chat: they keep reading its graph, so this is not a success.
  if (chat === "not-revoked") {
    return NextResponse.json(
      { ok: false, removed: true, chat, sync, access: "not-revoked", error: `${login} left the space but can still read its graph: run pnpm kg:sync` },
      { status: 502 },
    );
  }
  return NextResponse.json({ ok: true, removed: true, chat, sync, access: "revoked" });
}
