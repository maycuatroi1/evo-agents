import { HubError } from "../hub";

// The platform's own client of the hub, for provisioning alone: it carries the platform's hub admin token
// (HUB_ADMIN_TOKEN), never an organization's or a person's, and nothing an organization runs reaches it. Each route
// here is in contracts/hub-seam.json.

export interface HubApp {
  name: string;
  secret: string;
}

export interface HubWebhook {
  id: number;
  url: string;
  events: string[];
  active: boolean;
}

export interface Sink {
  id: string;
  /** "hub" for the hub's own sink, through which the hub reads the project's data for its task runs. */
  kind: "hub" | "agent-session" | "llm-backend" | "writeback-target" | "cli" | "channel";
  clearance: { level: string; location?: string };
}

export interface Registration {
  levels: string[];
  locations: string[];
  default_label: { level: string; location?: string; integrity?: "T" | "U" };
  /** The project's sinks; the hub replaces the ones it holds with these on each PUT. */
  sinks?: Sink[];
  harness: { name: string; workspace: string; path: string };
}

export interface DlpPolicy {
  mode: "off" | "redact" | "block";
  kinds: string[];
  keywords: string[];
}

export type HubRole = "reader" | "writer" | "admin";

/** A provider account on the hub: the platform's key to a language model provider, kept by the hub as one of the
 * platform's secrets, and the projects whose task runs may use it. */
export interface ProviderAccount {
  provider: string;
  /** The name of the platform's hub secret that holds the key, never its value. */
  from_secret?: string;
  models?: string[];
  models_from?: "endpoint" | "catalog";
  projects: string[];
  workers?: string[];
}

export interface PlatformHub {
  whoami(): Promise<{ login: string; admin: boolean }>;
  /** A new app and its secret; null when the name is taken already (409). */
  createApp(name: string): Promise<HubApp | null>;
  /** Revoke an app and end its sessions; false when there is none of that name. */
  revokeApp(name: string): Promise<boolean>;
  registerProject(project: string, reg: Registration): Promise<void>;
  putDlpPolicy(project: string, policy: DlpPolicy): Promise<void>;
  listWebhooks(project: string): Promise<HubWebhook[]>;
  createWebhook(project: string, hook: { url: string; events: string[]; active: boolean }): Promise<HubWebhook & { secret: string }>;
  rotateWebhookSecret(project: string, id: number): Promise<string>;
  workerProjects(workerId: string): Promise<string[]>;
  setWorkerProjects(workerId: string, projects: string[]): Promise<void>;
  putGrant(project: string, login: string, role: HubRole, maxLevel: string): Promise<void>;
  /** The platform's provider account of this name; null when there is none. */
  providerAccount(name: string): Promise<ProviderAccount | null>;
  putProviderAccount(name: string, account: ProviderAccount): Promise<void>;
  setProviderAccountProjects(name: string, projects: string[]): Promise<void>;
}

export interface PlatformHubConfig {
  hubUrl: string;
  adminToken: string;
  /** The SaaS worker every organization's project is added to. */
  workerId: string;
  fetch?: typeof fetch;
}

const seg = encodeURIComponent;

/** The platform's hub client over HTTP. */
export function platformHub(cfg: PlatformHubConfig): PlatformHub {
  const f = cfg.fetch ?? fetch;
  const call = async (method: string, path: string, body?: unknown, ok: number[] = []): Promise<Response> => {
    const res = await f(`${cfg.hubUrl}${path}`, {
      method,
      headers: { Authorization: `Bearer ${cfg.adminToken}`, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
      redirect: "manual",
    });
    if (!res.ok && !ok.includes(res.status)) {
      const detail = await res.text().catch(() => "");
      throw new HubError(res.status, `the hub refused ${method} ${path.replace(/\?.*$/, "")} (${res.status})${detail ? `: ${detail.slice(0, 300)}` : ""}`);
    }
    return res;
  };
  return {
    async whoami() {
      return (await (await call("GET", `/v1/auth/whoami`)).json()) as { login: string; admin: boolean };
    },
    async createApp(name) {
      const res = await call("POST", `/v1/admin/auth-apps`, { name }, [409]);
      return res.status === 409 ? null : ((await res.json()) as HubApp);
    },
    async revokeApp(name) {
      const res = await call("DELETE", `/v1/admin/auth-apps/${seg(name)}`, undefined, [404]);
      return res.status !== 404;
    },
    async registerProject(project, reg) {
      await call("PUT", `/v1/projects/${seg(project)}`, reg);
    },
    async putDlpPolicy(project, policy) {
      await call("PUT", `/v1/projects/${seg(project)}/dlp-policy`, policy);
    },
    async listWebhooks(project) {
      return (await (await call("GET", `/v1/projects/${seg(project)}/webhooks`)).json()) as HubWebhook[];
    },
    async createWebhook(project, hook) {
      return (await (await call("POST", `/v1/projects/${seg(project)}/webhooks`, hook)).json()) as HubWebhook & { secret: string };
    },
    async rotateWebhookSecret(project, id) {
      return ((await (await call("POST", `/v1/projects/${seg(project)}/webhooks/${id}/rotate-secret`)).json()) as { secret: string }).secret;
    },
    async workerProjects(workerId) {
      return ((await (await call("GET", `/v1/workers/${seg(workerId)}`)).json()) as { projects?: string[] }).projects ?? [];
    },
    async setWorkerProjects(workerId, projects) {
      await call("PATCH", `/v1/workers/${seg(workerId)}`, { projects });
    },
    async putGrant(project, login, role, maxLevel) {
      await call("PUT", `/v1/admin/projects/${seg(project)}/grants/${seg(login)}`, { role, max_level: maxLevel });
    },
    async providerAccount(name) {
      const res = await call("GET", `/v1/provider-accounts/${seg(name)}`, undefined, [404]);
      return res.status === 404 ? null : ((await res.json()) as ProviderAccount);
    },
    async putProviderAccount(name, account) {
      await call("PUT", `/v1/provider-accounts/${seg(name)}`, account);
    },
    async setProviderAccountProjects(name, projects) {
      await call("PATCH", `/v1/provider-accounts/${seg(name)}`, { projects });
    },
  };
}

/** The platform's hub client from the environment (HUB_URL, HUB_ADMIN_TOKEN, SAAS_WORKER_ID), read here and only here:
 * the app's config() does not carry the admin token, so no code of an organization's request can reach it. */
export function platformHubFrom(env: Record<string, string | undefined> = process.env): PlatformHubConfig & { hub: PlatformHub } {
  const need = (name: string) => {
    const v = env[name]?.trim();
    if (!v) throw new Error(`missing environment variable ${name}`);
    return v;
  };
  const cfg = { hubUrl: need("HUB_URL").replace(/\/+$/, ""), adminToken: need("HUB_ADMIN_TOKEN"), workerId: need("SAAS_WORKER_ID") };
  return { ...cfg, hub: platformHub(cfg) };
}
