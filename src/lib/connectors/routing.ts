import type { CrewMember } from "../crew/profiles";
import type { CrewRole } from "../crew/roles";
import { CREW_ROLES } from "../crew/roles";
import type { GateResult, Refusal } from "./governance";
import { connectorById, defaultRoute, ROUTE_SLOTS, servesCapability, slotById, type Route, type RouteTarget } from "./registry";

// The Routing table: which model each agent's task calls first and which it falls back to. Pure: the service runs it
// with the gate's verdicts, the Connectors screen with the same verdicts to say which way a call would go now.

export const sameTarget = (a: RouteTarget | null, b: RouteTarget | null) => !!a && !!b && a.connector === b.connector && a.model === b.model;
export const targetKey = (t: RouteTarget) => `${t.connector}:${t.model}`;

/** Why a route cannot be saved, or null. */
export function routeProblem(route: Route): string | null {
  const slot = slotById(route.slot);
  if (!slot) return "no such task";
  for (const [name, t] of [["primary", route.primary], ["fallback", route.fallback]] as const) {
    if (!t) continue;
    const c = connectorById(t.connector);
    if (!c) return `the ${name} connector is unknown`;
    if (!servesCapability(c, t.model, slot.capability)) return `the ${name} model does not make ${slot.capability}`;
  }
  if (!route.primary && route.fallback) return "a fallback needs a primary";
  if (sameTarget(route.primary, route.fallback)) return "the fallback is the primary";
  if (route.monthlyCapUsd !== null && !(route.monthlyCapUsd >= 0)) return "the cap must be zero or more";
  return null;
}

/** Every slot's route: the saved one, or the default. */
export function routesWith(saved: Route[]): Route[] {
  return ROUTE_SLOTS.map((s) => saved.find((r) => r.slot === s.id) ?? defaultRoute(s.id));
}

export interface Skip {
  target: RouteTarget;
  reason: Refusal;
  message: string;
}

export interface Choice {
  target: RouteTarget;
  mode: "live" | "sandbox";
  /** The primary this call fell back from, and why. */
  fallbackFrom: Skip | null;
}

/** Walk primary then fallback; the first the gate lets through is called. Null with the reasons when none is. */
export function choose(route: Route, verdict: (t: RouteTarget) => GateResult): { choice: Choice | null; skipped: Skip[] } {
  const skipped: Skip[] = [];
  for (const target of [route.primary, route.fallback]) {
    if (!target) continue;
    const v = verdict(target);
    if (v.ok) return { choice: { target, mode: v.mode, fallbackFrom: skipped[0] ?? null }, skipped };
    skipped.push({ target, reason: v.reason, message: v.message });
  }
  return { choice: null, skipped };
}

/** The refusals after which the fallback is tried: a provider error too, once the primary was called and failed. */
export const FALLS_BACK: ReadonlySet<Refusal> = new Set<Refusal>(["disabled", "space_off", "not_approved", "level", "connector_cap", "agent_cap", "error"]);

/** The hub models of each crew role's profile, primary first: a model the gate refuses now (not approved, over a cap)
 * goes after the other, or out when it may not run at all. The hub's runtime runs the first of the allowlist. */
export function crewModels(routes: Route[], verdict: (t: RouteTarget, route: Route) => GateResult): Record<CrewRole, { models: string[]; skipped: Skip[] }> {
  const out = Object.fromEntries(CREW_ROLES.map((r) => [r, { models: [] as string[], skipped: [] as Skip[] }])) as Record<CrewRole, { models: string[]; skipped: Skip[] }>;
  for (const route of routes) {
    const slot = slotById(route.slot);
    if (!slot || slot.capability !== "language" || !(CREW_ROLES as readonly string[]).includes(slot.agent)) continue;
    const role = slot.agent as CrewRole;
    const ok: string[] = [];
    const later: string[] = [];
    for (const t of [route.primary, route.fallback]) {
      if (!t) continue;
      const v = verdict(t, route);
      if (v.ok) ok.push(t.model);
      else {
        out[role].skipped.push({ target: t, reason: v.reason, message: v.message });
        // A cap passed this month: still runnable when nothing else is, after the others.
        if (v.reason === "connector_cap" || v.reason === "agent_cap") later.push(t.model);
      }
    }
    out[role].models = [...new Set([...ok, ...(ok.length ? [] : later)])];
  }
  return out;
}

/** The crew with each role's model allowlist set from the Routing table; a role with no model routed keeps its own. */
export function applyCrewModels(crew: CrewMember[], picked: Record<CrewRole, { models: string[] }>): CrewMember[] {
  return crew.map((m) => {
    const models = picked[m.role]?.models ?? [];
    if (!models.length) return m;
    return { ...m, permissions: { ...m.permissions, model: { mode: "allowlist", allow: models } } };
  });
}
