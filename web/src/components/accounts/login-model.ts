import { MAX_SECRET_BYTES, SECRET_NAME, type SecretSummary, type SecretWrite } from "./login-queries";
import { type Account, CLAUDE_TOKEN_VAR } from "./queries";

const DAY_MS = 24 * 60 * 60 * 1000;

export type LoginForm = {
  name: string;
  projects: string[];
  workers: string[];
  pools: string[];
  expires: string;
};

export type LoginField = "name" | "projects" | "expires" | "token" | "code";
export const LOGIN_FIELDS: readonly LoginField[] = ["name", "projects", "expires", "token", "code"];

export type LoginProblem =
  | "nameRequired"
  | "nameInvalid"
  | "nameOther"
  | "projectsRequired"
  | "expiresRequired"
  | "expiresInvalid"
  | "expiresPast"
  | "tokenRequired"
  | "tokenApiKey"
  | "tokenSpaces"
  | "tokenTooLong"
  | "codeRequired"
  | "codeSpaces";

export type LoginProblems = Partial<Record<LoginField, LoginProblem>>;

export function utcDay(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

export function defaultExpiryDay(now: number): string {
  const today = new Date(now);
  return utcDay(Date.UTC(today.getUTCFullYear() + 1, today.getUTCMonth(), today.getUTCDate()) - DAY_MS);
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

export function expiresAtOf(day: string): string | undefined {
  if (!DAY.test(day)) return undefined;
  const at = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(at.getTime()) || at.toISOString().slice(0, 10) !== day) return undefined;
  return at.toISOString();
}

export function emptyLoginForm(now: number): LoginForm {
  return { name: "", projects: [], workers: [], pools: [], expires: defaultExpiryDay(now) };
}

export function renewForm(account: Pick<Account, "name" | "projects" | "workers" | "pools">, now: number): LoginForm {
  const { name, projects, workers, pools } = account;
  return { name, projects: [...projects], workers: [...workers], pools: [...pools], expires: defaultExpiryDay(now) };
}

export type NameMatch = { kind: "free" } | { kind: "account"; account: Account } | { kind: "other"; secret: SecretSummary };

export function nameMatch(name: string, accounts: readonly Account[], secrets: readonly SecretSummary[]): NameMatch {
  const account = accounts.find((item) => item.name === name);
  if (account?.env_var === CLAUDE_TOKEN_VAR) return { kind: "account", account };
  if (account) return { kind: "other", secret: { name, kind: "env", env_var: account.env_var } };
  const secret = secrets.find((item) => item.name === name);
  if (secret?.kind === "env" && secret.env_var === CLAUDE_TOKEN_VAR) return { kind: "free" }; // listed once the accounts reload
  return secret ? { kind: "other", secret } : { kind: "free" };
}

function utf8Bytes(text: string): number {
  return new TextEncoder().encode(text).length;
}

export function tokenProblem(token: string): LoginProblem | null {
  const value = token.trim();
  if (!value) return "tokenRequired";
  if (value.startsWith("sk-ant-api")) return "tokenApiKey";
  if (/[\s\u0000-\u001f\u007f]/.test(value)) return "tokenSpaces";
  if (utf8Bytes(value) > MAX_SECRET_BYTES) return "tokenTooLong";
  return null;
}

function nameProblems(form: LoginForm, { renewing, match }: { renewing: boolean; match: NameMatch }): LoginProblems {
  const found: LoginProblems = {};
  if (!renewing) {
    if (!form.name) found.name = "nameRequired";
    else if (!SECRET_NAME.test(form.name)) found.name = "nameInvalid";
    else if (match.kind === "other") found.name = "nameOther";
  }
  return found;
}

export function loginProblems(
  form: LoginForm,
  token: string,
  { renewing, match, now }: { renewing: boolean; match: NameMatch; now: number },
): LoginProblems {
  const found = nameProblems(form, { renewing, match });
  if (form.projects.length === 0) found.projects = "projectsRequired";
  const end = form.expires ? expiresAtOf(form.expires) : null;
  if (end === null) found.expires = "expiresRequired";
  else if (end === undefined) found.expires = "expiresInvalid";
  else if (Date.parse(end) <= now) found.expires = "expiresPast";
  const problem = tokenProblem(token);
  if (problem) found.token = problem;
  return found;
}

export function loginBody(form: LoginForm, token: string): SecretWrite {
  return {
    kind: "env",
    env_var: CLAUDE_TOKEN_VAR,
    projects: [...form.projects],
    workers: [...form.workers],
    pools: [...form.pools],
    expires_at: expiresAtOf(form.expires) ?? null,
    value: token.trim(),
  };
}

export function shellWord(text: string): string {
  return /^[A-Za-z0-9._/:=@%+-]+$/.test(text) ? text : `'${text.replace(/'/g, `'\\''`)}'`;
}

export function loginCommand(form: LoginForm, { renewing, now }: { renewing: boolean; now: number }): { text: string; complete: boolean } {
  const named = SECRET_NAME.test(form.name);
  const words = ["evo-agents", "hub", "account", "login", named ? form.name : "<name>"];
  let complete = named;
  if (!renewing) {
    if (form.projects.length === 0) {
      words.push("--project", "<project>");
      complete = false;
    }
    for (const project of form.projects) words.push("--project", shellWord(project));
    for (const worker of form.workers) words.push("--worker", shellWord(worker));
    for (const pool of form.pools) words.push("--pool", shellWord(pool));
  }
  if (form.expires && form.expires !== defaultExpiryDay(now) && expiresAtOf(form.expires)) words.push("--expires", form.expires);
  return { text: words.join(" "), complete };
}

export function signInProblems(form: LoginForm, code: string, { renewing, match }: { renewing: boolean; match: NameMatch }): LoginProblems {
  const found = nameProblems(form, { renewing, match });
  if (!renewing && form.projects.length === 0) found.projects = "projectsRequired";
  const value = code.trim();
  if (!value) found.code = "codeRequired";
  else if (/\s/.test(value)) found.code = "codeSpaces";
  return found;
}

export function suggestedName(taken: Iterable<string>): string {
  const names = new Set(taken);
  if (!names.has("claude")) return "claude";
  for (let index = 2; ; index += 1) if (!names.has(`claude-${index}`)) return `claude-${index}`;
}
