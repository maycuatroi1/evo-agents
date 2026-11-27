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
export const FALLS_BACK: ReadonlySet<Refusal> = new Set<Refusal>(["disabled", "space_off", "not_approved", "level", "connector_cap", "agent_cap", "budget", "error"]);

/** A crew role's language models from the Routing table. `routed` says the table names a model for one of its tasks,
 * so an empty `models` means every routed model is refused now, not that the role keeps its own allowlist. */
export interface CrewPick {
  models: string[];
  skipped: Skip[];
  routed: boolean;
}

/** The hub models of each crew role's profile, primary first: a model the gate refuses now (not approved, over a cap)
 * goes after the other, or out when it may not run at all. The hub's runtime runs the first of the allowlist. */
export function crewModels(routes: Route[], verdict: (t: RouteTarget, route: Route) => GateResult): Record<CrewRole, CrewPick> {
  const out = Object.fromEntries(CREW_ROLES.map((r) => [r, { models: [] as string[], skipped: [] as Skip[], routed: false }])) as Record<CrewRole, CrewPick>;
  for (const route of routes) {
    const slot = slotById(route.slot);
    if (!slot || slot.capability !== "language" || !(CREW_ROLES as readonly string[]).includes(slot.agent)) continue;
    const role = slot.agent as CrewRole;
    const ok: string[] = [];
    const later: string[] = [];
    for (const t of [route.primary, route.fallback]) {
      if (!t) continue;
      out[role].routed = true;
      const v = verdict(t, route);
      if (v.ok) ok.push(t.model);
      else {
        out[role].skipped.push({ target: t, reason: v.reason, message: v.message });
        // A cap passed this month: still runnable when nothing else is, after the others.
        if (v.reason === "connector_cap" || v.reason === "agent_cap") later.push(t.model);
      }
    }
    out[role].models = [...new Set([...out[role].models, ...ok, ...(ok.length ? [] : later)])];
  }
  return out;
}

const CAPS: ReadonlySet<Refusal> = new Set<Refusal>(["connector_cap", "agent_cap"]);

/** The models the gate refuses outright now (not approved, switched off, off for the space, not runnable): out of
 * every allowlist, routed or not. A model past a cap is still runnable and stays. */
export function refusedModels(picked: Record<CrewRole, CrewPick>): Set<string> {
  const runnable = new Set(Object.values(picked).flatMap((p) => p.models));
  const out = new Set<string>();
  for (const p of Object.values(picked)) for (const s of p.skipped) if (!CAPS.has(s.reason) && !runnable.has(s.target.model)) out.add(s.target.model);
  return out;
}

export interface CrewBlocked {
  role: CrewRole;
  handle: string;
  /** Why the role may run no model now. */
  message: string;
}

/** The crew with each role's model allowlist set from the Routing table, and the roles left with no model to run.
 * A routed role gets its runnable models, or an empty allowlist when every routed model is refused (never the old
 * list, which may hold the refused one). A role with no route keeps its own allowlist less the refused models. */
// The provider accounts a profile may lease: those serving the models it may run. The hub's runtime takes a model's
// account through the agent's credential axis, so a closed axis leaves every hub-routed model with no account.
function accountsFor(models: string[], accountsOf: (model: string) => string[]): string[] {
  return [...new Set(models.flatMap(accountsOf))].sort();
}

const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);

export function applyCrewModels(
  crew: CrewMember[],
  picked: Record<CrewRole, CrewPick>,
  accountsOf: (model: string) => string[] = () => [],
): { crew: CrewMember[]; blocked: CrewBlocked[] } {
  const refused = refusedModels(picked);
  const blocked: CrewBlocked[] = [];
  const next = crew.map((m) => {
    const p = picked[m.role];
    const current = m.permissions.model;
    let allow: string[];
    if (p?.routed) allow = p.models;
    else if (current.mode === "allowlist") allow = current.allow.filter((x) => !refused.has(x));
    else return m;
    if (!allow.length) {
      const why = p?.routed ? p.skipped.map((s) => s.message).join("; ") : "every model of its own allowlist is refused";
      blocked.push({ role: m.role, handle: m.handle, message: why || "no model may run" });
    }
    const credential = { mode: "allowlist" as const, allow: accountsFor(allow, accountsOf) };
    const cred = m.permissions.credential;
    if (current.mode === "allowlist" && sameList(current.allow, allow) && cred.mode === "allowlist" && sameList([...cred.allow].sort(), credential.allow)) return m;
    return { ...m, permissions: { ...m.permissions, model: { mode: "allowlist" as const, allow }, credential } };
  });
  return { crew: next, blocked };
}
