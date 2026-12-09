import { readFile } from "node:fs/promises";
import path from "node:path";
import { and, desc, eq, inArray, sql } from "drizzle-orm";
import { orgDb } from "@/db/client";
import type { ControlDb } from "@/db/control/client";
import { orgs } from "@/db/control/schema";
import { members } from "@/db/schema";
import { HUB_ROLE, maxLevelFor } from "../access/model";
import type { Actor } from "../access/store";
import { saveBudget } from "../budgets/store";
import { runInOrg } from "../tenant/context";
import { pgDirectory, SECRET } from "../tenant/directory";
import type { OrgStatus } from "../tenant/host";
import { openOptional, unwrapDataKey } from "../tenant/keys";
import { markDone, orgNames, provisionOrg, setOrgSecrets, type ProvisionDeps } from "../tenant/provision";
import { LEGACY_DLP_KINDS } from "../dlp-kinds";
import { HubError } from "../hub";
import type { DlpPolicy, PlatformHub, ProviderAccount, Registration } from "./hub-admin";

// The platform's approval of an organization: what it gets on the hub, made with the platform's hub admin token, and
// its AI turned on. Each step is recorded in the control plane once done (orgs.provisioned, after provisioning's own
// steps) and each is safe to run again: a rerun after a failure part way finishes the rest and makes nothing twice.
//
//   hub-app      the hub app cw-<slug>, its secret sealed under the organization's key
//   hub-project  the hub project cw-<slug>, from presets/saas/hub-project.json, with its hub sink evo-hub (without
//                one the hub answers 404 to the project's task runs)
//   grants       the platform's own login and each active member, on the project; before the steps below, which
//                the hub refuses (403) to a login with no grant on the project, hub admin or not
//   dlp-policy   its DLP policy, from presets/saas/dlp-policy.json; the older kinds alone on a hub that refuses the
//                newer ones
//   models       the project bound to the platform's hub provider accounts of presets/saas/provider-accounts.json, so
//                its task runs reach the OpenAI and Gemini language models with the platform's keys
//   webhook      a project webhook to <slug>.<root>/api/webhooks/hub, its secret sealed
//   worker       the project added to the SaaS worker (SAAS_WORKER_ID)
//   budget       the workspace's monthly Budgets cap, in the organization's database

export const HUB_STEPS = ["hub-app", "hub-project", "grants", "dlp-policy", "models", "webhook", "worker", "budget"] as const;
export type HubStep = (typeof HUB_STEPS)[number];

/** The monthly cap the console's field starts at, in USD. */
export const DEFAULT_BUDGET_USD = 50;
export const WEBHOOK_EVENTS = ["run.state", "task.result", "chat.message", "curator.proposal"];

/** Who the Budgets cap and its audit line are written for. */
const PLATFORM: Actor = { id: null, login: "platform", name: "Platform", role: "admin", status: "active" };

export class ApprovalError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApprovalError";
  }
}

export interface ApproveDeps {
  provision: ProvisionDeps;
  hub: PlatformHub;
  /** The SaaS worker the organization's project is added to. */
  workerId: string;
  /** The organization's subdomain as the hub reaches it, e.g. https://acme.example.com. */
  orgUrl(slug: string): string;
  /** Drop the directory's cached record of the slug once its status changed. */
  forget?(slug: string): void;
  /** Where presets/ is (the working directory's, unless given). */
  presetsDir?: string;
}

export async function template<T>(deps: Pick<ApproveDeps, "presetsDir">, file: string, slug: string): Promise<T> {
  const raw = await readFile(path.join(deps.presetsDir ?? path.resolve("presets"), "saas", file), "utf8");
  const parsed = JSON.parse(raw.replaceAll("{slug}", slug)) as T & { $comment?: string };
  delete parsed.$comment;
  return parsed;
}

/** The hub sink every organization's project carries, through which the hub reads it for task runs. */
export const HUB_SINK = "evo-hub";

/** The registration with a hub sink: the preset's when it names one, else HUB_SINK clearing the top level (the hub
 * answers 404 to the task runs of a project with no hub sink). */
export function withHubSink(reg: Registration): Registration {
  const sinks = reg.sinks ?? [];
  if (sinks.some((s) => s.kind === "hub")) return reg;
  return { ...reg, sinks: [...sinks, { id: HUB_SINK, kind: "hub", clearance: { level: reg.levels.at(-1)! } }] };
}

export type ProviderAccountPreset = { accounts: Record<string, Omit<ProviderAccount, "projects">> };

/** Bind `project` to each of the platform's provider accounts: an account the hub lacks is made with it, one it has
 * gets it added to its projects. The accounts whose projects changed. */
export async function bindProviderAccounts(hub: PlatformHub, project: string, preset: ProviderAccountPreset): Promise<string[]> {
  const changed: string[] = [];
  for (const [name, spec] of Object.entries(preset.accounts)) {
    const had = await hub.providerAccount(name);
    if (!had) await hub.putProviderAccount(name, { ...spec, projects: [project] });
    else if (!had.projects.includes(project)) await hub.setProviderAccountProjects(name, [...had.projects, project]);
    else continue;
    changed.push(name);
  }
  return changed;
}

/** Put the project's DLP policy; a hub that refuses kinds it does not know (400, 422) gets the policy with the
 * older kinds alone, which every hub knows. The policy the hub took. */
export async function putDlpPolicy(hub: PlatformHub, project: string, policy: DlpPolicy): Promise<DlpPolicy> {
  try {
    await hub.putDlpPolicy(project, policy);
    return policy;
  } catch (e) {
    const legacy = { ...policy, kinds: policy.kinds.filter((k) => (LEGACY_DLP_KINDS as readonly string[]).includes(k)) };
    if (!(e instanceof HubError) || ![400, 422].includes(e.status) || legacy.kinds.length === policy.kinds.length) throw e;
    await hub.putDlpPolicy(project, legacy);
    return legacy;
  }
}

async function rowOf(control: ControlDb, slug: string) {
  const [row] = await control.select().from(orgs).where(eq(orgs.slug, slug));
  if (!row) throw new ApprovalError(404, `${slug}: no such organization`);
  return row;
}

/** Approve the organization: run the steps not done yet, then turn it active. The steps this run did. */
export async function approveOrg(deps: ApproveDeps, slug: string, opts: { budgetUsd?: number } = {}): Promise<{ ran: HubStep[] }> {
  const { control, master } = deps.provision;
  const budgetUsd = opts.budgetUsd ?? DEFAULT_BUDGET_USD;
  if (!Number.isFinite(budgetUsd) || budgetUsd <= 0 || budgetUsd > 1_000_000) throw new ApprovalError(400, "the budget is a number of USD above 0");
  const first = await rowOf(control, slug);
  if (first.status === "pending_verification") throw new ApprovalError(409, `${slug}: the sign-up's address is not verified yet`);
  // A suspended organization's hub app is revoked, and the hub never gives a revoked app's name out again.
  if (first.status === "suspended") throw new ApprovalError(409, `${slug}: the organization is suspended and its hub app revoked`);
  await provisionOrg(deps.provision, slug);
  const names = orgNames(slug);
  const project = `cw-${slug}`;
  const reg = withHubSink(await template<Registration>(deps, "hub-project.json", slug));
  const ran: HubStep[] = [];
  for (const step of HUB_STEPS) {
    const row = await rowOf(control, slug);
    if (row.provisioned.includes(step)) continue;
    const key = unwrapDataKey(master, row.id, row.dataKey!);
    switch (step) {
      case "hub-app": {
        if (openOptional(key, SECRET.hubAppSecret, row.sealedHubAppSecret)) break;
        const app = await deps.hub.createApp(names.hubApp);
        // The hub keeps an app's name for good, revoked or not, and shows its secret once: an app there whose secret
        // the control plane lacks (a run that died between the two) cannot be taken over, only reported.
        if (!app) throw new ApprovalError(409, `${slug}: the hub app ${names.hubApp} exists already and its secret is not in the control plane`);
        await setOrgSecrets(control, master, slug, { hubAppSecret: app.secret });
        break;
      }
      case "hub-project":
        await deps.hub.registerProject(project, reg);
        await control.update(orgs).set({ hubProject: project, updatedAt: sql`now()` }).where(eq(orgs.slug, slug));
        break;
      case "dlp-policy":
        await putDlpPolicy(deps.hub, project, await template<DlpPolicy>(deps, "dlp-policy.json", slug));
        break;
      case "models":
        await bindProviderAccounts(deps.hub, project, await template<ProviderAccountPreset>(deps, "provider-accounts.json", slug));
        break;
      case "webhook": {
        const url = `${deps.orgUrl(slug).replace(/\/+$/, "")}/api/webhooks/hub`;
        const had = (await deps.hub.listWebhooks(project)).find((w) => w.url === url);
        if (had && openOptional(key, SECRET.webhookSecret, row.sealedWebhookSecret)) break;
        const secret = had ? await deps.hub.rotateWebhookSecret(project, had.id) : (await deps.hub.createWebhook(project, { url, events: WEBHOOK_EVENTS, active: true })).secret;
        await setOrgSecrets(control, master, slug, { webhookSecret: secret });
        break;
      }
      case "grants": {
        const top = maxLevelFor("admin", reg.levels);
        const me = await deps.hub.whoami();
        await deps.hub.putGrant(project, me.login, "admin", top);
        const org = (await pgDirectory(control, master).bySlug(slug))!;
        const people = await runInOrg(org, () =>
          orgDb(org).select({ login: members.hubLogin, role: members.workspaceRole }).from(members).where(eq(members.status, "active")),
        );
        for (const m of people) await deps.hub.putGrant(project, m.login, HUB_ROLE[m.role], maxLevelFor(m.role, reg.levels));
        break;
      }
      case "worker": {
        const projects = await deps.hub.workerProjects(deps.workerId);
        if (!projects.includes(project)) await deps.hub.setWorkerProjects(deps.workerId, [...projects, project]);
        break;
      }
      case "budget": {
        const org = (await pgDirectory(control, master).bySlug(slug))!;
        await runInOrg(org, () =>
          saveBudget(orgDb(org), PLATFORM, { level: "workspace", subject: "", period: "month", limitUsd: budgetUsd, thresholds: [50, 80, 100], atLimit: "block" }),
        );
        break;
      }
    }
    await markDone(control, slug, step);
    ran.push(step);
  }
  await control
    .update(orgs)
    .set({ status: "active", approvedAt: sql`now()`, suspendedAt: null, updatedAt: sql`now()` })
    .where(and(eq(orgs.slug, slug), inArray(orgs.status, ["pending_approval", "active"] as OrgStatus[])));
  deps.forget?.(slug);
  return { ran };
}

/** Suspend the organization: its subdomain stops serving (sign-in included) and its hub app is revoked, which ends its
 * people's hub sessions. Running it again revokes nothing twice. */
export async function suspendOrg(deps: Pick<ApproveDeps, "hub" | "forget"> & { control: ControlDb }, slug: string): Promise<void> {
  const { control } = deps;
  const row = await rowOf(control, slug);
  await control.update(orgs).set({ status: "suspended", suspendedAt: sql`now()`, updatedAt: sql`now()` }).where(eq(orgs.id, row.id));
  deps.forget?.(slug);
  await deps.hub.revokeApp(row.hubApp);
}

export interface OrgListing {
  slug: string;
  name: string;
  status: OrgStatus;
  hubProject: string | null;
  provisioned: string[];
  createdAt: Date;
  approvedAt: Date | null;
  suspendedAt: Date | null;
  platformKeysOn: boolean;
  platformCapUsd: number;
}

/** Every organization, newest first, for the console: names and status, no secret. */
export async function listOrgs(control: ControlDb): Promise<OrgListing[]> {
  return control
    .select({
      slug: orgs.slug,
      name: orgs.name,
      status: orgs.status,
      hubProject: orgs.hubProject,
      provisioned: orgs.provisioned,
      createdAt: orgs.createdAt,
      approvedAt: orgs.approvedAt,
      suspendedAt: orgs.suspendedAt,
      platformKeysOn: orgs.platformKeysOn,
      platformCapUsd: orgs.platformCapUsd,
    })
    .from(orgs)
    .orderBy(desc(orgs.createdAt));
}
