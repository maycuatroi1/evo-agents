import { utf8Bytes } from "@/components/runs/run-model";
import { envVarProblem } from "@/lib/secret-rules";

import {
  MAX_SECRET_BYTES,
  MAX_URL_PREFIX_CHARS,
  MAX_USERNAME_CHARS,
  SECRET_NAME,
  type Secret,
  type SecretKind,
  type SecretWrite,
} from "./queries";

export { envVarProblem };

export type SecretForm = {
  name: string;
  kind: SecretKind;
  envVar: string;
  urlPrefix: string;
  username: string;
  projects: string[];
  workers: string[];
  pools: string[];
  expires: string;
  value: string;
};

export type SecretField = "name" | "envVar" | "urlPrefix" | "username" | "projects" | "expires" | "value";
export const SECRET_FIELDS: readonly SecretField[] = ["name", "envVar", "urlPrefix", "username", "projects", "expires", "value"];

export type SecretProblem =
  | "nameRequired"
  | "nameInvalid"
  | "nameTaken"
  | "envVarRequired"
  | "envVarInvalid"
  | "envVarDenied"
  | "urlPrefixRequired"
  | "urlPrefixInvalid"
  | "urlPrefixCredentials"
  | "urlPrefixGithub"
  | "usernameInvalid"
  | "projectsRequired"
  | "expiresInvalid"
  | "expiresRequired"
  | "expiresPast"
  | "valueRequired"
  | "valueTooLong"
  | "valueNul"
  | "valueLines";

export type SecretProblems = Partial<Record<SecretField, SecretProblem>>;

export function emptySecretForm(): SecretForm {
  return { name: "", kind: "env", envVar: "", urlPrefix: "", username: "", projects: [], workers: [], pools: [], expires: "", value: "" };
}

export function utcDay(iso: string): string {
  return new Date(iso).toISOString().slice(0, 10);
}

export function formOf(secret: Secret): SecretForm {
  return {
    name: secret.name,
    kind: secret.kind,
    envVar: secret.env_var ?? "",
    urlPrefix: secret.url_prefix ?? "",
    username: secret.username ?? "",
    projects: [...secret.projects],
    workers: [...secret.workers],
    pools: [...secret.pools],
    expires: secret.expires_at ? utcDay(secret.expires_at) : "",
    value: "",
  };
}

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

export function expiresAt(day: string, original?: Secret | null): string | null | undefined {
  if (!day) return null;
  if (original?.expires_at && utcDay(original.expires_at) === day) return original.expires_at;
  const match = DAY.exec(day);
  if (!match) return undefined;
  const at = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(at.getTime()) || at.toISOString().slice(0, 10) !== day) return undefined;
  return at.toISOString();
}


export function urlPrefixProblem(text: string): "urlPrefixRequired" | "urlPrefixInvalid" | "urlPrefixCredentials" | null {
  const trimmed = text.trim();
  if (!trimmed) return "urlPrefixRequired";
  if (trimmed.length > MAX_URL_PREFIX_CHARS) return "urlPrefixInvalid";
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    return "urlPrefixInvalid";
  }
  if (url.protocol !== "https:" || !url.hostname) return "urlPrefixInvalid";
  if (url.username || url.password) return "urlPrefixCredentials";
  if (url.search || url.hash || trimmed.includes("?") || trimmed.includes("#")) return "urlPrefixInvalid";
  if (!/^[a-z0-9._-]+$/.test(url.hostname)) return "urlPrefixInvalid";
  return null;
}

const CONTROL = /[\u0000-\u001f\u007f]/;

export function secretProblems(
  form: SecretForm,
  { adding, taken, original, now }: { adding: boolean; taken: readonly string[]; original?: Secret | null; now: number },
): SecretProblems {
  const found: SecretProblems = {};
  if (adding) {
    if (!form.name) found.name = "nameRequired";
    else if (!SECRET_NAME.test(form.name)) found.name = "nameInvalid";
    else if (taken.includes(form.name)) found.name = "nameTaken";
  }
  if (form.kind === "env") {
    const problem = envVarProblem(form.envVar.trim());
    if (problem) found.envVar = problem;
  } else {
    const problem = urlPrefixProblem(form.urlPrefix);
    if (problem) found.urlPrefix = problem;
    else if (form.kind === "forge" && new URL(form.urlPrefix.trim()).hostname === "github.com") found.urlPrefix = "urlPrefixGithub";
    const username = form.username.trim();
    if (form.kind === "git" && username && (username.length > MAX_USERNAME_CHARS || CONTROL.test(username))) found.username = "usernameInvalid";
  }
  if (form.projects.length === 0) found.projects = "projectsRequired";
  const end = expiresAt(form.expires, original);
  if (end === undefined) found.expires = "expiresInvalid";
  else if (end === null && form.kind === "forge") found.expires = "expiresRequired";
  else if (end !== null && Date.parse(end) <= now) found.expires = "expiresPast";
  if (!form.value) found.value = "valueRequired";
  else if (utf8Bytes(form.value) > MAX_SECRET_BYTES) found.value = "valueTooLong";
  else if (form.value.includes("\u0000")) found.value = "valueNul";
  else if (oneLine(form.kind) && /[\r\n]/.test(form.value)) found.value = "valueLines";
  return found;
}

export function oneLine(kind: SecretKind): boolean {
  return kind === "git" || kind === "forge";
}

export function secretBody(form: SecretForm, original?: Secret | null): SecretWrite {
  const target =
    form.kind === "env"
      ? { env_var: form.envVar.trim() }
      : form.kind === "forge"
        ? { url_prefix: form.urlPrefix.trim() }
        : { url_prefix: form.urlPrefix.trim(), ...(form.username.trim() ? { username: form.username.trim() } : {}) };
  return {
    kind: form.kind,
    ...target,
    projects: [...form.projects],
    workers: form.kind === "forge" ? [] : [...form.workers],
    pools: form.kind === "forge" ? [] : [...form.pools],
    expires_at: expiresAt(form.expires, original) ?? null,
    value: form.value,
  };
}

export function isExpired(secret: Pick<Secret, "expires_at">, now: number): boolean {
  return secret.expires_at !== null && Date.parse(secret.expires_at) <= now;
}
