import { levelAtMost, type Connector, type DataLevel, type Region } from "./registry";

// What IT security and Legal decided about a connector, and the gate every call passes. Pure and browser-safe: the
// Connectors screen shows the same verdict the server enforces.
//
// A connector with a key calls its provider only when IT security and Legal have both approved it, the review date
// has not passed and, for a provider whose data leaves for a jurisdiction that needs it (DeepSeek, Qwen, Kimi, GLM),
// the processing region is approved too. A connector without a key runs in sandbox mode: a deterministic stand-in
// that sends nothing anywhere, so it needs no approval, and the demo works before any contract is signed.

export interface Approval {
  by: string;
  at: string;
}

export interface Governance {
  connector: string;
  /** Where the contract says the data is processed; the registry's region until an admin records it. */
  region: Region | null;
  /** The contract's words: whether and how long prompts are kept, whether they train models, the IP indemnity. */
  retainsPrompts: string | null;
  trainsOnData: string | null;
  ipIndemnity: string | null;
  itApproval: Approval | null;
  legalApproval: Approval | null;
  regionApproval: Approval | null;
  /** YYYY-MM-DD: after this day the approvals lapse until someone reviews the connector again. */
  reviewBy: string | null;
  monthlyCapUsd: number | null;
  /** Switched off by an admin, whatever else holds. */
  disabled: boolean;
}

export function blankGovernance(connector: string): Governance {
  return {
    connector,
    region: null,
    retainsPrompts: null,
    trainsOnData: null,
    ipIndemnity: null,
    itApproval: null,
    legalApproval: null,
    regionApproval: null,
    reviewBy: null,
    monthlyCapUsd: null,
    disabled: false,
  };
}

/** The governance a connector calls the platform's key under: the platform approved its key, so IT and Legal are
 * approved where the organization has not recorded its own; the organization's switch and review date still hold. */
export function withPlatformApproval(g: Governance, approval: Approval): Governance {
  return { ...g, itApproval: g.itApproval ?? approval, legalApproval: g.legalApproval ?? approval, regionApproval: g.regionApproval ?? approval };
}

export type Missing = "it" | "legal" | "region" | "review";

/** What the connector still lacks to be called: none, it is approved. */
export function missingApprovals(c: Connector, g: Governance, now = new Date()): Missing[] {
  const out: Missing[] = [];
  if (!g.itApproval) out.push("it");
  if (!g.legalApproval) out.push("legal");
  if (c.regionGate && !g.regionApproval) out.push("region");
  if (g.reviewBy && g.reviewBy < now.toISOString().slice(0, 10)) out.push("review");
  return out;
}

export type ConnectorStatus = "live" | "approval" | "key" | "off";

/** The card's status: Off, Waiting for approval, Needs a key (or, for a language model, a hub provider account), Live. */
export function statusOf(c: Connector, g: Governance, ready: boolean, now = new Date()): ConnectorStatus {
  if (g.disabled) return "off";
  if (missingApprovals(c, g, now).length) return "approval";
  return ready ? "live" : "key";
}

export type Refusal =
  | "disabled"
  | "space_off"
  | "not_approved"
  | "level"
  | "connector_cap"
  | "agent_cap"
  | "budget"
  | "platform_cap"
  | "no_route"
  | "error";

export interface GateInput {
  connector: Connector;
  governance: Governance;
  hasKey: boolean;
  spaceEnabled: boolean;
  level: DataLevel;
  maxLevel: DataLevel;
  /** USD spent this month by the connector, by the route's agent task, and the call's estimate. */
  connectorSpentUsd: number;
  agentSpentUsd: number;
  agentCapUsd: number | null;
  estimateUsd: number;
  now?: Date;
}

export type GateResult = { ok: true; mode: "live" | "sandbox" } | { ok: false; reason: Refusal; message: string };

/** May this call go out, and how: the same answer for a test call, a crew call and a dispatch. */
export function gate(i: GateInput): GateResult {
  const name = i.connector.name;
  if (i.governance.disabled) return { ok: false, reason: "disabled", message: `${name} is switched off` };
  if (!i.spaceEnabled) return { ok: false, reason: "space_off", message: `${name} is not on for this brand space` };
  if (!levelAtMost(i.level, i.maxLevel)) {
    return { ok: false, reason: "level", message: `this route takes data up to ${i.maxLevel}, the call carries ${i.level}` };
  }
  if (!i.hasKey) return { ok: true, mode: "sandbox" };
  const missing = missingApprovals(i.connector, i.governance, i.now);
  if (missing.length) {
    return { ok: false, reason: "not_approved", message: `${name} is not approved yet (${missing.join(", ")})` };
  }
  const cap = i.governance.monthlyCapUsd;
  if (cap !== null && i.connectorSpentUsd + i.estimateUsd > cap) {
    return { ok: false, reason: "connector_cap", message: `${name} would pass its monthly cap of ${cap} USD` };
  }
  if (i.agentCapUsd !== null && i.agentSpentUsd + i.estimateUsd > i.agentCapUsd) {
    return { ok: false, reason: "agent_cap", message: `the agent's task would pass its monthly cap of ${i.agentCapUsd} USD` };
  }
  return { ok: true, mode: "live" };
}
