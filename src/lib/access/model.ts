import type { Role } from "@/db/access";

// Access admin, the parts with no database: the workspace roles, the permissions a profile turns on and off, how a
// permission resolves over its three levels, how IdP groups become roles, and what the hub grants of the members
// should be. The store (store.ts) and the hub sync (hub-sync.ts) only read and write what these decide.

export const WORKSPACE_ROLES = ["admin", "author", "reader"] as const;
export type WorkspaceRole = (typeof WORKSPACE_ROLES)[number];
const WORKSPACE_RANK: Record<WorkspaceRole, number> = { reader: 0, author: 1, admin: 2 };

export const PERMISSIONS = ["connector", "video", "skill", "rule", "budget"] as const;
export type Permission = (typeof PERMISSIONS)[number];

export type Level = "account" | "role" | "user";
export type Source = "builtin" | Level;

/** Before an admin sets anything: admins may do all of it, authors use connectors, export video and edit rules,
 * readers do none of it. */
export const BUILTIN: Record<WorkspaceRole, Record<Permission, boolean>> = {
  admin: { connector: true, video: true, skill: true, rule: true, budget: true },
  author: { connector: true, video: true, skill: false, rule: true, budget: false },
  reader: { connector: false, video: false, skill: false, rule: false, budget: false },
};

export function isWorkspaceRole(v: unknown): v is WorkspaceRole {
  return typeof v === "string" && (WORKSPACE_ROLES as readonly string[]).includes(v);
}
export function isPermission(v: unknown): v is Permission {
  return typeof v === "string" && (PERMISSIONS as readonly string[]).includes(v);
}

/** One switch a profile set: the account default (subject ""), a role (subject the role) or a person (their id). */
export interface Setting {
  level: Level;
  subject: string;
  permission: Permission;
  allowed: boolean;
}

export interface Resolved {
  allowed: boolean;
  source: Source;
}

/** A permission of one person: their own switch, else their role's, else the account default, else the built-in
 * default of their role. A deactivated person may do nothing. */
export function resolve(
  settings: readonly Setting[],
  who: { id: string; role: WorkspaceRole; status: MemberStatus },
  permission: Permission,
): Resolved {
  if (who.status === "deactivated") return { allowed: false, source: "user" };
  const find = (level: Level, subject: string) =>
    settings.find((s) => s.level === level && s.subject === subject && s.permission === permission);
  const hit = find("user", who.id) ?? find("role", who.role) ?? find("account", "");
  return hit ? { allowed: hit.allowed, source: hit.level } : { allowed: BUILTIN[who.role][permission], source: "builtin" };
}

/** What a level inherits when it sets nothing: the value the levels above give it (a role reads the account default,
 * a person reads their role). Setting a switch back to this value removes the switch. */
export function inherited(settings: readonly Setting[], level: Level, subject: string, role: WorkspaceRole, permission: Permission): boolean {
  if (level === "account") return BUILTIN[role][permission];
  const above = settings.filter((s) => !(s.level === level && s.subject === subject) && (level === "user" ? s.level !== "user" : s.level === "account"));
  return resolve(above, { id: subject, role, status: "active" }, permission).allowed;
}

export type MemberStatus = "active" | "invited" | "deactivated";

/** The brand-space roles, narrowest first, as ROLE_RANK of db/access ranks them; kept here so the Access screen's
 * client code does not pull the database schema in. */
export const SPACE_ROLES = ["viewer", "member", "team_lead", "creative_director", "cmo"] as const satisfies readonly Role[];
const SPACE_RANK = Object.fromEntries(SPACE_ROLES.map((r, i) => [r, i])) as Record<Role, number>;

// IdP groups.

export interface GroupMapping {
  claim: string;
  workspaceRole: WorkspaceRole;
  space: string | null;
  spaceRole: Role | null;
}

/** The groups a sign-in's claims carry: `groups` as a list, or as one string split on commas. */
export function groupsOf(claims: Record<string, unknown>): string[] {
  const raw = claims.groups;
  const list = Array.isArray(raw) ? raw : typeof raw === "string" ? raw.split(",") : [];
  return [...new Set(list.filter((g): g is string => typeof g === "string").map((g) => g.trim()).filter((g) => g && g.length <= 200))].slice(0, 200);
}

export interface FromGroups {
  /** The widest workspace role among the person's mapped groups; null when no group of theirs is mapped. */
  role: WorkspaceRole | null;
  /** The widest role in each brand space the mapped groups name. */
  spaces: Record<string, Role>;
}

/** A person gets the widest role among their groups, in the workspace and in each brand space. */
export function fromGroups(groups: readonly string[], mappings: readonly GroupMapping[]): FromGroups {
  const mine = mappings.filter((m) => groups.includes(m.claim));
  let role: WorkspaceRole | null = null;
  const spaces: Record<string, Role> = {};
  for (const m of mine) {
    if (!role || WORKSPACE_RANK[m.workspaceRole] > WORKSPACE_RANK[role]) role = m.workspaceRole;
    if (m.space && m.spaceRole) {
      const held = spaces[m.space];
      if (!held || SPACE_RANK[m.spaceRole] > SPACE_RANK[held]) spaces[m.space] = m.spaceRole;
    }
  }
  return { role, spaces };
}

/** A workspace role on top of a brand-space role: a reader of the workspace only reads, whatever the space says. */
export function effectiveSpaceRole(spaceRole: Role | null, workspace: WorkspaceRole, status: MemberStatus): Role | null {
  if (!spaceRole || status === "deactivated") return null;
  return workspace === "reader" ? "viewer" : spaceRole;
}

// The hub grants of the members, kept in step with their roles in the app.

export type HubRole = "reader" | "writer" | "admin";

/** The fixed map from a workspace role to a role on the hub project of the spaces: an admin of the app runs the
 * crew's setup (agents, profiles), an author dispatches runs, a reader reads. Nothing else gives a hub role. */
export const HUB_ROLE: Record<WorkspaceRole, HubRole> = { admin: "admin", author: "writer", reader: "reader" };

export interface HubGrant {
  login: string;
  role: HubRole;
  max_level: string;
  granted_by: string | null;
}

export interface SyncMember {
  login: string;
  role: WorkspaceRole;
  status: MemberStatus;
}

export type GrantChange =
  | { kind: "put"; login: string; role: HubRole; maxLevel: string; from: HubRole | null }
  | { kind: "delete"; login: string; from: HubRole }
  | { kind: "keep"; login: string; reason: "same" | "not-ours" | "ops" };

/** The label an app role reaches on the project's ladder: admins and authors the top, readers the lowest. */
export function maxLevelFor(role: WorkspaceRole, ladder: readonly string[]): string {
  if (!ladder.length) throw new Error("the project has no label ladder");
  return role === "reader" ? ladder[0]! : ladder[ladder.length - 1]!;
}

/** What to change on one hub project so each member holds the grant their role maps to. The app makes a grant where
 * there is none and changes only the grants the ops identity gave: a grant someone gave by hand on the hub is never
 * raised, lowered or taken back by the app (raising it would also widen its label, and once the ops identity wrote it
 * the next sync would count it as its own). The ops identity's own grant is never touched, and nor is anyone the app
 * does not know. Invited people get no grant until they sign in. */
export function planGrants(members: readonly SyncMember[], grants: readonly HubGrant[], ladder: readonly string[], opsLogin: string): GrantChange[] {
  const lower = (s: string) => s.toLowerCase();
  const held = new Map(grants.map((g) => [lower(g.login), g]));
  const out: GrantChange[] = [];
  for (const m of members) {
    const g = held.get(lower(m.login));
    if (lower(m.login) === lower(opsLogin)) {
      out.push({ kind: "keep", login: m.login, reason: "ops" });
      continue;
    }
    const ours = !g || (g.granted_by !== null && lower(g.granted_by) === lower(opsLogin));
    if (m.status !== "active") {
      if (!g) continue;
      out.push(ours ? { kind: "delete", login: m.login, from: g.role } : { kind: "keep", login: m.login, reason: "not-ours" });
      continue;
    }
    const role = HUB_ROLE[m.role];
    const maxLevel = maxLevelFor(m.role, ladder);
    if (g && g.role === role && g.max_level === maxLevel) {
      out.push({ kind: "keep", login: m.login, reason: "same" });
    } else if (ours) {
      out.push({ kind: "put", login: m.login, role, maxLevel, from: g?.role ?? null });
    } else {
      out.push({ kind: "keep", login: m.login, reason: "not-ours" });
    }
  }
  return out;
}

// The audit log.

export type AuditCategory = "access" | "assets" | "budget" | "connector" | "mcp";
export const AUDIT_CATEGORIES: readonly AuditCategory[] = ["access", "assets", "budget", "connector", "mcp"];

export interface AuditRow {
  id: number;
  at: string;
  actorLogin: string;
  actorName: string;
  category: AuditCategory;
  action: string;
  target: string;
  result: "ok" | "warn" | "bad";
  detail: Record<string, unknown>;
}

function csvCell(v: string): string {
  // A cell a spreadsheet would read as a formula starts with a quote instead.
  const safe = /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;
  return /[",\r\n]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

/** The rows as CSV, exactly the rows given, oldest last as shown. */
export function auditCsv(rows: readonly AuditRow[]): string {
  const head = ["time", "actor_login", "actor", "category", "action", "target", "result"];
  const lines = rows.map((r) => [r.at, r.actorLogin, r.actorName, r.category, r.action, r.target, r.result].map(csvCell).join(","));
  return [head.join(","), ...lines].join("\r\n") + "\r\n";
}
