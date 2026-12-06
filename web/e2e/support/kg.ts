import { type APIRequestContext, expect, type Page } from "@playwright/test";

import type { components } from "../../src/lib/api/schema";

import { STACK_URL } from "./env";
import { type Account, HubAdmin, LEVELS, newAccount, registration, type Role, uniqueName } from "./hub";

export const AGENT = "claude-code@anthropic";
export const RUNBOOK = "docs:doc:runbook";
export const SHARED_NODE = "requirement:KB-01";
export const HUB_NODE = "requirement:KB-77";
export const CONTRACT = "deals:doc:acme-contract";
export const NOTES = 160;
export const DOCS_SHA = "4f1c2e7a9b3d5f60718293a4b5c6d7e8f9012345";
export const DEALS_SHA = "a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9";

export type Build = {
  id: number;
  status: "queued" | "running" | "succeeded" | "failed";
  content_hash: string | null;
  artifact_sha256: string | null;
  artifact_reused_from: number | null;
  artifact_pruned_at: string | null;
  nodes: number | null;
  edges: number | null;
  error: string | null;
};

export type KgProject = { project: string; writer: Account; build: Build };

export function kgRegistration(project: string) {
  return registration({
    levels: LEVELS,
    locations: ["any"],
    default_label: { level: "internal", integrity: "U" },
    sinks: [
      { id: AGENT, kind: "agent-session", clearance: { level: "customer" } },
      { id: "narrow-agent", kind: "agent-session", clearance: { level: "internal" } },
      { id: "hub", kind: "hub", clearance: { level: "customer" } },
    ],
    repos: [],
    harness: { name: project, workspace: "~/ws", path: `${project}-harness` },
  });
}

async function stack<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${STACK_URL}${path}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`hub_stack ${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function kgProject(admin: HubAdmin, prefix = "kg"): Promise<{ project: string; writer: Account }> {
  const project = uniqueName(prefix);
  const writer = newAccount("kg-writer");
  await admin.registerProject(project, kgRegistration(project));
  await admin.grant(project, writer.login, "writer", "customer");
  return { project, writer };
}

export async function seededKg(admin: HubAdmin): Promise<KgProject> {
  const { project, writer } = await kgProject(admin);
  const build = await stack<Build>("/kg/seed", { project, login: writer.login, id: writer.id });
  expect(build.status, `the fixture's build: ${build.error ?? ""}`).toBe("succeeded");
  return { project, writer, build };
}

export async function changeKg(project: string, writer: Account, extra: string): Promise<Build> {
  const build = await stack<Build>("/kg/seed", { project, login: writer.login, id: writer.id, extra });
  expect(build.status, `the changed fixture's build: ${build.error ?? ""}`).toBe("succeeded");
  return build;
}

export function queueBuild(project: string, writer: Account, run: boolean): Promise<Build> {
  return stack<Build>("/kg/build", { project, login: writer.login, id: writer.id, run });
}

export type KgUploadRow = components["schemas"]["KgUpload"];

export function extractUploads(project: string, account: Account): Promise<{ uploads: KgUploadRow[] }> {
  return stack("/kg/extract", { project, login: account.login, id: account.id });
}

export function uploadPath(project: string): string {
  return `/p/${project}/kg/upload`;
}

let shared: Promise<KgProject> | null = null;

export function sharedKg(): Promise<KgProject> {
  shared ??= seededKg(new HubAdmin());
  return shared;
}

export async function grantOn(project: string, login: string, role: Role, maxLevel: string): Promise<void> {
  await new HubAdmin().grant(project, login, role, maxLevel);
}

export function kgPath(project: string): string {
  return `/p/${project}/kg`;
}

export function buildsPath(project: string): string {
  return `/p/${project}/kg/builds`;
}

export async function explorerReady(page: Page, scope?: "overview" | "cluster" | "node"): Promise<void> {
  const canvas = page.getByTestId("kg-explorer-canvas");
  if (scope) await expect(canvas).toHaveAttribute("data-scope", scope);
  await expect(canvas).toHaveAttribute("data-ready", "true");
}

export async function explorerLabels(page: Page): Promise<number> {
  return Number((await page.getByTestId("kg-explorer-canvas").getAttribute("data-labels")) ?? 0);
}

export function nodePath(project: string, id: string, hops?: 1 | 2): string {
  const params = new URLSearchParams({ id });
  if (hops === 1) params.set("hops", "1");
  return `/p/${project}/kg/node?${params.toString()}`;
}

export async function kgContext(
  request: APIRequestContext,
  project: string,
  ids: string[],
  hops: number,
): Promise<{ nodes: { id: string }[]; edges: { src: string; rel: string; dst: string }[] }> {
  const csrf = (await (await request.get("/v1/auth/web/csrf")).json()) as { csrf: string; header: string };
  const response = await request.post(`/v1/kg/${project}/tools/kg_context`, {
    data: { arguments: { ids, hops, budget_tokens: 8000 }, sink: AGENT },
    headers: { [csrf.header]: csrf.csrf },
  });
  expect(response.status()).toBe(200);
  const result = await response.json();
  expect(result.isError ?? false).toBe(false);
  return result.structuredContent;
}

export async function neighbourRows(page: Page): Promise<{ node: string; rel: string; direction: string }[]> {
  return page.getByTestId("neighbour-row").evaluateAll((rows) =>
    rows.map((row) => ({
      node: row.getAttribute("data-node-id") ?? "",
      rel: row.getAttribute("data-rel") ?? "",
      direction: row.getAttribute("data-direction") ?? "",
    })),
  );
}

export async function open(page: Page, path: string): Promise<void> {
  await page.goto(path);
  await page.waitForFunction(() => document.querySelector('div[hidden][id^="S:"]') === null);
}

export async function graphReady(page: Page): Promise<void> {
  await expect(page.getByTestId("kg-canvas")).toHaveAttribute("data-ready", "true");
}
