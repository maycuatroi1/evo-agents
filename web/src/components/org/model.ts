import type { Route } from "next";

import { LEVELS, type Level, type OrgChart, type OrgRuns, type OrgSeat, type OrgUnit, type OrgUser, type OrgViewer, ROLES, type SeatRole } from "./queries";

export const ENDS_SOON_DAYS = 7;
const DAY_MS = 86_400_000;

export function utcDay(now: number): string {
  return new Date(now).toISOString().slice(0, 10);
}

function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / DAY_MS);
}

export function levelRank(level: Level): number {
  return LEVELS.indexOf(level);
}

export function rootOf(units: readonly OrgUnit[]): OrgUnit | undefined {
  return units.find((unit) => unit.parent === null);
}

export function ancestors(units: readonly OrgUnit[], slug: string): OrgUnit[] {
  const bySlug = new Map(units.map((unit) => [unit.slug, unit]));
  const chain: OrgUnit[] = [];
  let current = bySlug.get(slug);
  while (current && !chain.includes(current)) {
    chain.push(current);
    current = current.parent === null ? undefined : bySlug.get(current.parent);
  }
  return chain;
}

export function isBelow(units: readonly OrgUnit[], slug: string, above: string): boolean {
  return ancestors(units, slug).some((unit) => unit.slug === above && unit.slug !== slug);
}

export function endDay(units: readonly OrgUnit[], seat: OrgSeat): string | null {
  const days = [seat.ends_on, ...ancestors(units, seat.unit).map((unit) => (unit.kind === "cohort" ? unit.ends_on : null))];
  const set = days.filter((day): day is string => Boolean(day)).sort();
  return set[0] ?? null;
}

export function isEnded(units: readonly OrgUnit[], seat: OrgSeat, today: string): boolean {
  if (seat.ended_at) return true;
  const day = endDay(units, seat);
  return day !== null && day < today;
}

export type SeatNote = { kind: "ended" } | { kind: "endsSoon"; days: number; day: string } | null;

export function seatNote(units: readonly OrgUnit[], seat: OrgSeat, today: string): SeatNote {
  if (isEnded(units, seat, today)) return { kind: "ended" };
  const day = endDay(units, seat);
  if (day === null) return null;
  const days = daysBetween(today, day);
  return days <= ENDS_SOON_DAYS ? { kind: "endsSoon", days, day } : null;
}

export type UnitNode = { unit: OrgUnit; seats: OrgSeat[]; children: UnitNode[] };

export function buildTree(chart: Pick<OrgChart, "units" | "seats">, today: string, all: boolean): UnitNode | null {
  const root = rootOf(chart.units);
  if (!root) return null;
  const shown = chart.units.filter((unit) => all || !unit.archived_at);
  const seats = chart.seats.filter((seat) => all || !isEnded(chart.units, seat, today));
  const node = (unit: OrgUnit, seen: Set<string>): UnitNode => {
    seen.add(unit.slug);
    const children = shown
      .filter((child) => child.parent === unit.slug && !seen.has(child.slug))
      .sort((a, b) => a.name.localeCompare(b.name) || a.slug.localeCompare(b.slug));
    return {
      unit,
      seats: seats.filter((seat) => seat.unit === unit.slug).sort(seatOrder),
      children: children.map((child) => node(child, seen)),
    };
  };
  return node(root, new Set());
}

function seatOrder(a: OrgSeat, b: OrgSeat): number {
  const key = (seat: OrgSeat) => `${seat.login === null ? 1 : 0}${seat.role === "lead" ? 0 : 1}${seat.login ?? seat.agent ?? ""}`;
  return key(a).localeCompare(key(b)) || a.id - b.id;
}

export function subtree(units: readonly OrgUnit[], slug: string): Set<string> {
  return new Set(units.filter((unit) => unit.slug === slug || isBelow(units, unit.slug, slug)).map((unit) => unit.slug));
}

// Rights, as `evo_agents.hub.org` gives them.

export type Rights = {
  createUnder: (parent: OrgUnit) => boolean;
  editUnit: (unit: OrgUnit) => boolean;
  seat: (unit: string, role: SeatRole) => boolean;
  seatCeiling: (seat: OrgSeat) => boolean;
  roles: (unit: string) => SeatRole[];
  levels: Level[];
  any: boolean;
};

export function rightsOf(viewer: OrgViewer, units: readonly OrgUnit[]): Rights {
  const led = viewer.leads;
  const below = (slug: string) => led.some((top) => isBelow(units, slug, top));
  const seat = (unit: string, role: SeatRole) =>
    viewer.admin || below(unit) || (led.includes(unit) && (role === "member" || role === "intern"));
  return {
    createUnder: (parent) => viewer.admin || led.includes(parent.slug) || below(parent.slug),
    editUnit: (unit) => viewer.admin || below(unit.slug),
    seat,
    seatCeiling: (target) => viewer.admin || (target.login !== viewer.login && seat(target.unit, target.role)),
    roles: (unit) => ROLES.filter((role) => seat(unit, role)),
    levels: viewer.admin ? [...LEVELS] : LEVELS.filter((level) => levelRank(level) <= levelRank(viewer.effective)),
    any: viewer.admin || led.length > 0,
  };
}

// Runs and people

export type PersonRuns = { total: number; projects: { project: string; running: number }[] };

export function runsByLogin(runs: OrgRuns | undefined): Map<string, PersonRuns> {
  const found = new Map<string, PersonRuns>();
  for (const { login, project, running } of runs?.running ?? []) {
    const entry = found.get(login) ?? { total: 0, projects: [] };
    entry.total += running;
    entry.projects.push({ project, running });
    found.set(login, entry);
  }
  for (const entry of found.values()) entry.projects.sort((a, b) => b.running - a.running || a.project.localeCompare(b.project));
  return found;
}

export function runsHref(project: string, login: string): Route {
  return `/p/${encodeURIComponent(project)}/runs?state=active&q=${encodeURIComponent(login)}` as Route;
}

export function unplaced(users: readonly OrgUser[], chart: Pick<OrgChart, "units" | "seats">, today: string): OrgUser[] {
  const root = rootOf(chart.units)?.slug;
  const placed = new Set(
    chart.seats.filter((seat) => seat.login && seat.unit !== root && !isEnded(chart.units, seat, today)).map((seat) => seat.login),
  );
  return users.filter((user) => user.grants.length > 0 && !placed.has(user.login)).sort((a, b) => a.login.localeCompare(b.login));
}

export function knownLogins(chart: Pick<OrgChart, "seats">, users: readonly OrgUser[] = []): string[] {
  const logins = [...chart.seats.map((seat) => seat.login), ...users.map((user) => user.login)];
  return [...new Set(logins.filter((login): login is string => Boolean(login)))].sort((a, b) => a.localeCompare(b));
}
