import { and, count, desc, eq, gte, ilike, inArray, isNotNull, isNull, lte, ne, or, sql } from "drizzle-orm";
import type { Role } from "@/db/access";
import type { Db } from "@/db/client";
import {
  assets,
  auditLog,
  campaigns,
  deactivations,
  members,
  permissionSettings,
  spaceMembers,
  spaces,
  ssoGroupMappings,
  videoCuts,
} from "@/db/schema";
import {
  fromGroups,
  PERMISSIONS,
  resolve,
  type AuditCategory,
  type AuditRow,
  type GroupMapping,
  type MemberStatus,
  type Permission,
  type Resolved,
  type Setting,
  type WorkspaceRole,
} from "./model";

// Access admin in the database: members with their workspace role and status, the permission switches, the IdP
// group mappings, deactivation with the move of a person's work, and the audit log. Every change an admin makes is
// written to the audit log in the same transaction.

export const UNDO_DAYS = 30;
export const AUDIT_KEEP_DAYS = 400;

export interface Actor {
  id: string | null;
  login: string;
  name: string;
  role: WorkspaceRole;
  status: MemberStatus;
}

/** The person behind a login. Someone signed in with no member row yet is an active author: that is the default a
 * member row starts with. */
export async function actorOf(db: Db, login: string, name?: string): Promise<Actor> {
  const [m] = await db
    .select({ id: members.id, name: members.displayName, role: members.workspaceRole, status: members.status })
    .from(members)
    .where(eq(members.hubLogin, login));
  return m ? { id: m.id, login, name: m.name, role: m.role, status: m.status } : { id: null, login, name: name ?? login, role: "author", status: "active" };
}

/** True when the login stands for a deactivated member: the session check refuses them on every route. */
export async function isDeactivated(db: Db, login: string): Promise<boolean> {
  const [m] = await db.select({ status: members.status }).from(members).where(eq(members.hubLogin, login));
  return m?.status === "deactivated";
}

export async function loadSettings(db: Db): Promise<Setting[]> {
  const rows = await db.select().from(permissionSettings);
  return rows.filter((r): r is typeof r & { permission: Permission } => (PERMISSIONS as readonly string[]).includes(r.permission));
}

/** May this person do `permission`? An admin of the organization (Session.admin, from their workspace role) may do
 * everything. */
export async function can(db: Db, who: { login: string; admin: boolean }, permission: Permission): Promise<Resolved & { actor: Actor }> {
  const actor = await actorOf(db, who.login);
  if (who.admin && actor.status !== "deactivated") return { allowed: true, source: "builtin", actor };
  return { ...resolve(await loadSettings(db), { id: actor.id ?? "", role: actor.role, status: actor.status }, permission), actor };
}

/** An admin of the app: an active member whose workspace role is admin (Session.admin says the same). */
export async function isWorkspaceAdmin(db: Db, who: { login: string; admin: boolean }): Promise<boolean> {
  const actor = await actorOf(db, who.login);
  if (actor.status === "deactivated") return false;
  return who.admin || actor.role === "admin";
}

// The audit log.

export interface AuditEntry {
  actor: { login: string; name: string };
  category: AuditCategory;
  action: string;
  target: string;
  result: "ok" | "warn" | "bad";
  detail?: Record<string, unknown>;
}

export async function audit(db: Pick<Db, "insert">, e: AuditEntry): Promise<void> {
  await db.insert(auditLog).values({
    actorLogin: e.actor.login,
    actorName: e.actor.name,
    category: e.category,
    action: e.action,
    target: e.target.slice(0, 500),
    result: e.result,
    detail: e.detail ?? {},
  });
}

export interface AuditFilter {
  category?: AuditCategory;
  q?: string;
  from?: Date;
  to?: Date;
  limit?: number;
}

export async function listAudit(db: Db, f: AuditFilter): Promise<AuditRow[]> {
  const like = f.q ? `%${f.q.replace(/[\\%_]/g, (c) => `\\${c}`)}%` : null;
  const rows = await db
    .select()
    .from(auditLog)
    .where(
      and(
        f.category ? eq(auditLog.category, f.category) : undefined,
        like ? or(ilike(auditLog.actorName, like), ilike(auditLog.actorLogin, like), ilike(auditLog.target, like), ilike(auditLog.action, like)) : undefined,
        f.from ? gte(auditLog.at, f.from) : undefined,
        f.to ? lte(auditLog.at, f.to) : undefined,
      ),
    )
    .orderBy(desc(auditLog.at), desc(auditLog.id))
    .limit(Math.min(f.limit ?? 200, 5000));
  return rows.map((r) => ({ ...r, at: r.at.toISOString() }));
}

// Members.

export interface UserView {
  id: string;
  login: string;
  name: string;
  email: string | null;
  role: WorkspaceRole;
  status: MemberStatus;
  source: "sso" | "invite";
  groups: string[];
  spaces: { slug: string; name: string; role: Role; viaSso: boolean }[];
  owns: { assets: number; campaigns: number; cuts: number };
  can: Record<Permission, Resolved>;
  deactivation: { at: string; heir: string; moved: number; undoUntil: string | null } | null;
}

export async function listUsers(db: Db): Promise<UserView[]> {
  const [rows, memberships, settings, ownedAssets, ownedCampaigns, ownedCuts, gone] = await Promise.all([
    db.select().from(members).orderBy(members.displayName),
    db
      .select({ memberId: spaceMembers.memberId, slug: spaces.slug, name: spaces.name, role: spaceMembers.role, viaSso: spaceMembers.viaSso })
      .from(spaceMembers)
      .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId))
      .orderBy(spaces.name),
    loadSettings(db),
    db.select({ by: assets.createdBy, n: count() }).from(assets).where(ne(assets.status, "aborted")).groupBy(assets.createdBy),
    db.select({ by: campaigns.createdBy, n: count() }).from(campaigns).groupBy(campaigns.createdBy),
    db.select({ by: videoCuts.createdBy, n: count() }).from(videoCuts).groupBy(videoCuts.createdBy),
    db
      .select({ memberId: deactivations.memberId, at: deactivations.createdAt, heir: members.displayName, moved: deactivations.moved })
      .from(deactivations)
      .innerJoin(members, eq(members.id, deactivations.heirId))
      .where(isNull(deactivations.undoneAt))
      .orderBy(desc(deactivations.createdAt)),
  ]);
  const tally = (list: { by: string; n: number }[]) => new Map(list.map((r) => [r.by, Number(r.n)]));
  const [a, c, v] = [tally(ownedAssets), tally(ownedCampaigns), tally(ownedCuts)];
  return rows.map((m) => {
    const d = gone.find((g) => g.memberId === m.id);
    const undoUntil = d ? new Date(d.at.getTime() + UNDO_DAYS * 86_400_000) : null;
    return {
      id: m.id,
      login: m.hubLogin,
      name: m.displayName,
      email: m.email,
      role: m.workspaceRole,
      status: m.status,
      source: m.source,
      groups: m.ssoGroups,
      spaces: memberships.filter((s) => s.memberId === m.id).map(({ slug, name, role, viaSso }) => ({ slug, name, role, viaSso })),
      owns: { assets: a.get(m.id) ?? 0, campaigns: c.get(m.id) ?? 0, cuts: v.get(m.id) ?? 0 },
      can: Object.fromEntries(PERMISSIONS.map((p) => [p, resolve(settings, { id: m.id, role: m.workspaceRole, status: m.status }, p)])) as Record<Permission, Resolved>,
      deactivation:
        m.status === "deactivated" && d
          ? {
              at: d.at.toISOString(),
              heir: d.heir,
              moved: d.moved.assets.length + d.moved.campaigns.length + d.moved.cuts.length,
              undoUntil: undoUntil && undoUntil.getTime() > Date.now() ? undoUntil.toISOString() : null,
            }
          : null,
    };
  });
}

export class AccessError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The workspace role of a person whose IdP groups map to none: the default of the members table. */
const DEFAULT_ROLE: WorkspaceRole = "author";

/** Invite a person by hand: their role does not follow an IdP group, and they get access at their first sign-in. */
export async function invite(db: Db, by: Actor, input: { login: string; email: string; name: string; role: WorkspaceRole }): Promise<void> {
  await db.transaction(async (tx) => {
    const [held] = await tx.select({ id: members.id }).from(members).where(eq(members.hubLogin, input.login));
    if (held) throw new AccessError(409, `${input.login} is already a member`);
    await tx.insert(members).values({ hubLogin: input.login, displayName: input.name, email: input.email, workspaceRole: input.role, status: "invited", source: "invite" });
    await audit(tx, { actor: by, category: "access", action: "user.invite", target: `${input.name} (${input.login}), ${input.role}`, result: "ok" });
  });
}

async function memberOf(db: Pick<Db, "select">, login: string) {
  const [m] = await db.select().from(members).where(eq(members.hubLogin, login));
  if (!m) throw new AccessError(404, `no member ${login}`);
  return m;
}

/** Change a person's workspace role by hand: from then on it no longer follows their IdP groups. An admin cannot lower
 * their own role, so the workspace keeps an admin. */
export async function setRole(db: Db, by: Actor, login: string, role: WorkspaceRole): Promise<void> {
  if (login === by.login && role !== "admin") throw new AccessError(409, "you cannot lower your own role");
  await db.transaction(async (tx) => {
    const m = await memberOf(tx, login);
    if (m.workspaceRole === role && m.source === "invite") return;
    await tx.update(members).set({ workspaceRole: role, source: "invite" }).where(eq(members.id, m.id));
    await audit(tx, { actor: by, category: "access", action: "user.role", target: `${m.displayName}: ${m.workspaceRole} to ${role}`, result: "ok" });
  });
}

/** Set one switch of a profile, or clear it (`allowed` null) so the level inherits again. */
export async function setSetting(
  db: Db,
  by: Actor,
  s: { level: Setting["level"]; subject: string; permission: Permission; allowed: boolean | null },
  label: string,
): Promise<void> {
  await db.transaction(async (tx) => {
    const key = and(eq(permissionSettings.level, s.level), eq(permissionSettings.subject, s.subject), eq(permissionSettings.permission, s.permission));
    if (s.allowed === null) {
      await tx.delete(permissionSettings).where(key);
    } else {
      await tx
        .insert(permissionSettings)
        .values({ level: s.level, subject: s.subject, permission: s.permission, allowed: s.allowed, updatedBy: by.login })
        .onConflictDoUpdate({
          target: [permissionSettings.level, permissionSettings.subject, permissionSettings.permission],
          set: { allowed: s.allowed, updatedBy: by.login, updatedAt: new Date() },
        });
    }
    const state = s.allowed === null ? "inherit" : s.allowed ? "on" : "off";
    await audit(tx, { actor: by, category: "access", action: "profile.change", target: `${label}: ${s.permission} ${state}`, result: "ok", detail: { ...s } });
  });
}

export interface Moved {
  assets: string[];
  campaigns: string[];
  cuts: string[];
}

/** Deactivate a person: sign-in and every route stop at once, and their assets, campaigns and video cuts move to the
 * heir. Versions, pins, sign-offs and the audit log keep naming who made them; with `keepName` false, the person's
 * name in the app becomes "Former member" (the audit log, written before, still names them). */
export async function deactivate(db: Db, by: Actor, input: { login: string; heir: string; keepName: boolean }): Promise<Moved> {
  if (input.login === by.login) throw new AccessError(409, "you cannot deactivate yourself");
  if (input.login === input.heir) throw new AccessError(400, "the heir must be someone else");
  return db.transaction(async (tx) => {
    const m = await memberOf(tx, input.login);
    if (m.status === "deactivated") throw new AccessError(409, `${m.displayName} is already deactivated`);
    const heir = await memberOf(tx, input.heir);
    if (heir.status !== "active" || heir.workspaceRole === "reader") throw new AccessError(409, "the heir must be an active admin or author");
    const moved: Moved = {
      assets: (await tx.update(assets).set({ createdBy: heir.id }).where(and(eq(assets.createdBy, m.id), ne(assets.status, "aborted"))).returning({ id: assets.id })).map((r) => r.id),
      campaigns: (await tx.update(campaigns).set({ createdBy: heir.id }).where(eq(campaigns.createdBy, m.id)).returning({ id: campaigns.id })).map((r) => r.id),
      cuts: (await tx.update(videoCuts).set({ createdBy: heir.id }).where(eq(videoCuts.createdBy, m.id)).returning({ id: videoCuts.id })).map((r) => r.id),
    };
    await tx
      .update(members)
      .set({ status: "deactivated", deactivatedAt: new Date(), ...(input.keepName ? {} : { displayName: "Former member" }) })
      .where(eq(members.id, m.id));
    await tx.insert(deactivations).values({ memberId: m.id, heirId: heir.id, moved, keepName: input.keepName, formerName: m.displayName, createdBy: by.login });
    await audit(tx, {
      actor: by,
      category: "access",
      action: "user.deactivate",
      target: `${m.displayName}: ${moved.assets.length} assets, ${moved.campaigns.length} campaigns, ${moved.cuts.length} cuts moved to ${heir.displayName}`,
      result: "ok",
      detail: { login: m.hubLogin, heir: heir.hubLogin, keepName: input.keepName, moved },
    });
    return moved;
  });
}

/** Undo a deactivation within 30 days: the person signs in again, their name comes back, and what moved to the heir
 * and the heir still holds moves back. */
export async function reactivate(db: Db, by: Actor, login: string, now = new Date()): Promise<void> {
  await db.transaction(async (tx) => {
    const m = await memberOf(tx, login);
    if (m.status !== "deactivated") throw new AccessError(409, `${m.displayName} is not deactivated`);
    const [d] = await tx
      .select()
      .from(deactivations)
      .where(and(eq(deactivations.memberId, m.id), isNull(deactivations.undoneAt)))
      .orderBy(desc(deactivations.createdAt))
      .limit(1);
    if (!d || now.getTime() - d.createdAt.getTime() > UNDO_DAYS * 86_400_000) {
      throw new AccessError(409, `a deactivation is undone within ${UNDO_DAYS} days only`);
    }
    const back = (ids: string[]) => (ids.length ? ids : ["00000000-0000-0000-0000-000000000000"]);
    await tx.update(assets).set({ createdBy: m.id }).where(and(inArray(assets.id, back(d.moved.assets)), eq(assets.createdBy, d.heirId)));
    await tx.update(campaigns).set({ createdBy: m.id }).where(and(inArray(campaigns.id, back(d.moved.campaigns)), eq(campaigns.createdBy, d.heirId)));
    await tx.update(videoCuts).set({ createdBy: m.id }).where(and(inArray(videoCuts.id, back(d.moved.cuts)), eq(videoCuts.createdBy, d.heirId)));
    await tx.update(members).set({ status: "active", deactivatedAt: null, displayName: d.formerName }).where(eq(members.id, m.id));
    await tx.update(deactivations).set({ undoneAt: now }).where(eq(deactivations.id, d.id));
    await audit(tx, { actor: by, category: "access", action: "user.reactivate", target: d.formerName, result: "ok" });
  });
}

// IdP groups.

export interface MappingView extends GroupMapping {
  id: string;
  spaceName: string | null;
  members: number;
}

export async function listMappings(db: Db): Promise<MappingView[]> {
  const rows = await db
    .select({ id: ssoGroupMappings.id, claim: ssoGroupMappings.claim, workspaceRole: ssoGroupMappings.workspaceRole, space: spaces.slug, spaceName: spaces.name, spaceRole: ssoGroupMappings.spaceRole })
    .from(ssoGroupMappings)
    .leftJoin(spaces, eq(spaces.id, ssoGroupMappings.spaceId))
    .orderBy(ssoGroupMappings.claim);
  const groups = await db.select({ groups: members.ssoGroups }).from(members).where(ne(members.status, "deactivated"));
  return rows.map((r) => ({ ...r, members: groups.filter((g) => g.groups.includes(r.claim)).length }));
}

export async function addMapping(db: Db, by: Actor, m: GroupMapping): Promise<void> {
  await db.transaction(async (tx) => {
    let spaceId: string | null = null;
    if (m.space) {
      const [s] = await tx.select({ id: spaces.id }).from(spaces).where(eq(spaces.slug, m.space));
      if (!s) throw new AccessError(404, `no space ${m.space}`);
      spaceId = s.id;
    }
    await tx.insert(ssoGroupMappings).values({ claim: m.claim, workspaceRole: m.workspaceRole, spaceId, spaceRole: m.space ? m.spaceRole : null, createdBy: by.login });
    await reapplyMappings(tx, by);
    await audit(tx, {
      actor: by,
      category: "access",
      action: "group.map",
      target: `groups=${m.claim}: ${m.workspaceRole}${m.space ? `, ${m.space} ${m.spaceRole}` : ""}`,
      result: "ok",
    });
  });
}

export async function deleteMapping(db: Db, by: Actor, id: string): Promise<void> {
  await db.transaction(async (tx) => {
    const [gone] = await tx.delete(ssoGroupMappings).where(eq(ssoGroupMappings.id, id)).returning({ claim: ssoGroupMappings.claim });
    if (!gone) throw new AccessError(404, "no such mapping");
    await audit(tx, { actor: by, category: "access", action: "group.unmap", target: `groups=${gone.claim}`, result: "ok" });
    await reapplyMappings(tx, by);
  });
}

type Tx = Parameters<Parameters<Db["transaction"]>[0]>[0];
type MappingRow = { claim: string; workspaceRole: WorkspaceRole; space: string | null; spaceId: string | null; spaceRole: Role | null };

async function mappingRows(tx: Tx): Promise<MappingRow[]> {
  return tx
    .select({ claim: ssoGroupMappings.claim, workspaceRole: ssoGroupMappings.workspaceRole, space: spaces.slug, spaceId: spaces.id, spaceRole: ssoGroupMappings.spaceRole })
    .from(ssoGroupMappings)
    .leftJoin(spaces, eq(spaces.id, ssoGroupMappings.spaceId));
}

/** The workspace role a person gets from their groups: the widest mapped one, or the default when none is mapped,
 * unless an admin invited them or set their role by hand ("invite"), which no group changes. */
function roleFrom(source: "sso" | "invite", mapped: WorkspaceRole | null, held: WorkspaceRole | undefined): WorkspaceRole {
  return source === "sso" ? (mapped ?? DEFAULT_ROLE) : (held ?? DEFAULT_ROLE);
}

/** Give the brand-space roles the groups map to and take back the ones a group gave before. A role an admin set by
 * hand in a space stays. */
async function applySpaces(tx: Tx, memberId: string, mapped: Record<string, Role>, rows: MappingRow[]): Promise<void> {
  const spaceIds = new Map(rows.filter((r) => r.space && r.spaceId).map((r) => [r.space!, r.spaceId!]));
  for (const [slug, spaceRole] of Object.entries(mapped)) {
    const spaceId = spaceIds.get(slug)!;
    const [existing] = await tx
      .select({ viaSso: spaceMembers.viaSso })
      .from(spaceMembers)
      .where(and(eq(spaceMembers.spaceId, spaceId), eq(spaceMembers.memberId, memberId)));
    if (existing && !existing.viaSso) continue;
    await tx
      .insert(spaceMembers)
      .values({ spaceId, memberId, role: spaceRole, viaSso: true })
      .onConflictDoUpdate({ target: [spaceMembers.spaceId, spaceMembers.memberId], set: { role: spaceRole } });
  }
  const keep = Object.keys(mapped).map((slug) => spaceIds.get(slug)!);
  await tx
    .delete(spaceMembers)
    .where(
      and(
        eq(spaceMembers.memberId, memberId),
        eq(spaceMembers.viaSso, true),
        keep.length ? sql`${spaceMembers.spaceId} not in (${sql.join(keep.map((k) => sql`${k}`), sql`, `)})` : undefined,
      ),
    );
}

/** After a mapping changes: apply the mappings again to every active member who signed in, from the groups of their
 * last sign-in. Who never signed in has no groups known yet: their next sign-in applies them. */
async function reapplyMappings(tx: Tx, by: Actor): Promise<void> {
  const rows = await mappingRows(tx);
  for (const m of await tx.select().from(members).where(and(eq(members.status, "active"), isNotNull(members.lastSignInAt)))) {
    const mapped = fromGroups(m.ssoGroups, rows);
    await applySpaces(tx, m.id, mapped.spaces, rows);
    const role = roleFrom(m.source, mapped.role, m.workspaceRole);
    if (role === m.workspaceRole) continue;
    await tx.update(members).set({ workspaceRole: role }).where(eq(members.id, m.id));
    await audit(tx, { actor: by, category: "access", action: "user.role", target: `${m.displayName}: ${m.workspaceRole} to ${role}`, result: "ok" });
  }
}

/** At each sign-in: refuse a deactivated person, turn an invitation into a member, and apply the person's groups:
 * the workspace role (see roleFrom) and the brand-space roles (see applySpaces). */
export async function signIn(
  db: Db,
  who: { login: string; name?: string; email?: string; groups: string[] },
): Promise<{ ok: true } | { ok: false; reason: "deactivated" }> {
  return db.transaction(async (tx) => {
    const [held] = await tx.select().from(members).where(eq(members.hubLogin, who.login));
    if (held?.status === "deactivated") return { ok: false as const, reason: "deactivated" as const };
    const rows = await mappingRows(tx);
    const mapped = fromGroups(who.groups, rows);
    const source = held?.source ?? "sso";
    const role = roleFrom(source, mapped.role, held?.workspaceRole);
    const name = who.name || held?.displayName || who.login;
    const [m] = await tx
      .insert(members)
      .values({ hubLogin: who.login, displayName: name, email: who.email ?? null, workspaceRole: role, source, ssoGroups: who.groups, lastSignInAt: new Date() })
      .onConflictDoUpdate({
        target: members.hubLogin,
        set: { displayName: name, workspaceRole: role, ssoGroups: who.groups, status: "active", lastSignInAt: new Date(), ...(who.email ? { email: who.email } : {}) },
      })
      .returning({ id: members.id });
    await applySpaces(tx, m!.id, mapped.spaces, rows);
    if (held && (held.workspaceRole !== role || held.status === "invited")) {
      await audit(tx, {
        actor: { login: "idp", name: "IdP sync" },
        category: "access",
        action: held.status === "invited" ? "user.accept" : "user.role",
        target: `${name}: ${held.workspaceRole} to ${role}`,
        result: "ok",
        detail: { groups: who.groups },
      });
    }
    return { ok: true as const };
  });
}

/** The active members and their roles, with the hub projects of the spaces each is in. */
export async function membersByProject(db: Db): Promise<{ members: { login: string; role: WorkspaceRole; status: MemberStatus }[]; projects: Map<string, Set<string>> }> {
  const all = await db.select({ login: members.hubLogin, role: members.workspaceRole, status: members.status }).from(members);
  const inSpaces = await db
    .select({ login: members.hubLogin, project: spaces.hubProject })
    .from(spaceMembers)
    .innerJoin(members, eq(members.id, spaceMembers.memberId))
    .innerJoin(spaces, eq(spaces.id, spaceMembers.spaceId));
  const projects = new Map<string, Set<string>>();
  for (const s of await db.select({ p: spaces.hubProject }).from(spaces)) if (s.p) projects.set(s.p, new Set());
  for (const r of inSpaces) if (r.project) projects.get(r.project)?.add(r.login);
  return { members: all, projects };
}
