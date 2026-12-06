import type { Decision } from "./queries";

export type CredentialRequest = NonNullable<Decision["credential_request"]>;

export const VALUE = "value";
export const AS_ME = "as_me";
export const BOTH = "both";
export const REFUSE = "refuse";

export const MAX_SECRET_BYTES = 16 * 1024;

export function credentialRequest(decision: Partial<Pick<Decision, "category" | "credential_request">>): CredentialRequest | null {
  return decision.category === "credential" ? (decision.credential_request ?? null) : null;
}

export function givesValue(option: string | null): boolean {
  return option === VALUE || option === BOTH;
}

export function grantsAccount(option: string | null): boolean {
  return option === AS_ME || option === BOTH;
}

export function credentialOption(decision: Pick<Decision, "options"> & Partial<Pick<Decision, "category" | "credential_request">>): string | null {
  const request = credentialRequest(decision);
  if (!request?.env_var) return null;
  return decision.options.some((option) => option.key === VALUE) ? VALUE : null;
}

export type ValueProblem = "missing" | "long" | "nul" | "inWords" | null;

export function valueProblem(option: string | null, value: string, words: string): ValueProblem {
  if (!givesValue(option)) return null;
  if (value === "") return "missing";
  if (new TextEncoder().encode(value).length > MAX_SECRET_BYTES) return "long";
  if (value.includes("\u0000")) return "nul";
  if (words.includes(value)) return "inWords";
  return null;
}

export function sendWords(option: string | null): "sendValue" | "sendAccount" | "sendBoth" | "sendRefuse" | null {
  if (option === VALUE) return "sendValue";
  if (option === AS_ME) return "sendAccount";
  if (option === BOTH) return "sendBoth";
  if (option === REFUSE) return "sendRefuse";
  return null;
}

export function footWords(option: string | null): "footValue" | "footAccount" | "footBoth" | null {
  if (option === BOTH) return "footBoth";
  if (option === VALUE) return "footValue";
  if (option === AS_ME) return "footAccount";
  return null;
}
