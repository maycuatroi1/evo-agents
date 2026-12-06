import { randomBytes } from "node:crypto";

import type { Page, Request } from "@playwright/test";

import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { API_URL } from "./env";
import { type Account, bearerClient, machineToken } from "./hub";

export type Secret = components["schemas"]["Secret"];
export type SecretWrite = components["schemas"]["SecretWrite"];
export type RunLease = components["schemas"]["RunLease"];

export function secretValue(label = "value"): string {
  return `e2e-${label}-${randomBytes(12).toString("hex")}`;
}

export async function putSecretByApi(account: Account, name: string, body: SecretWrite) {
  const api = bearerClient(await machineToken(account));
  return call(api.PUT("/v1/secrets/{name}", { params: { path: { name } }, body }));
}

export async function secretsOf(account: Account): Promise<Secret[]> {
  const api = bearerClient(await machineToken(account));
  return call(api.GET("/v1/secrets"));
}

export async function runCredentialsOf(account: Account, project: string, runId: number): Promise<{ status: number; body: unknown }> {
  const token = await machineToken(account);
  const response = await fetch(`${API_URL}/v1/projects/${project}/runs/${runId}/credentials`, { headers: { authorization: `Bearer ${token}` } });
  return { status: response.status, body: await response.json() };
}

export function recordResponses(page: Page): () => Promise<string[]> {
  const bodies: Promise<string>[] = [];
  const read = (request: Request) => {
    bodies.push(
      request.response().then(async (response) => {
        if (!response || (response.headers()["content-type"] ?? "").includes("text/event-stream")) return "";
        const timeout = new Promise<string>((resolve) => setTimeout(() => resolve(""), 5_000));
        return Promise.race([response.text().catch(() => ""), timeout]);
      }),
    );
  };
  page.on("requestfinished", read);
  return () => {
    page.off("requestfinished", read);
    return Promise.all(bodies);
  };
}
