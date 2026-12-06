import { expect } from "@playwright/test";

import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { API_URL } from "./env";
import { type Account, bearerClient, machineToken, newAccount } from "./hub";
import type { LiveWorker } from "./runs";
import { PROTOCOL_HEADER } from "./workers";

export type ShareWrite = components["schemas"]["ShareWrite"];
export type DoctorFinding = { code: string; severity: "high" | "medium" | "low"; detail: string };

export async function otherMember(prefix: string): Promise<Account> {
  const account = newAccount(prefix);
  await machineToken(account);
  return account;
}

export async function shareByApi(owner: Account, name: string, body: Omit<ShareWrite, "terms_ack"> & { terms_ack?: boolean }) {
  const api = bearerClient(await machineToken(owner));
  return call(api.POST("/v1/secrets/{name}/shares", { params: { path: { name } }, body: { terms_ack: false, ...body } }));
}

export async function doctorReport(live: LiveWorker, findings: DoctorFinding[]): Promise<void> {
  const response = await fetch(`${API_URL}/v1/worker/doctor`, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${live.token}`, ...PROTOCOL_HEADER },
    body: JSON.stringify({ findings }),
  });
  expect(response.status).toBe(200);
}

export async function narrowByApi(owner: Account, live: LiveWorker, slug: string): Promise<void> {
  const api = bearerClient(await machineToken(owner));
  await call(api.PUT("/v1/org/workers/{worker_id}/units/{slug}", { params: { path: { worker_id: live.worker.id, slug } } }));
}

export const CLEAN_REPORT: DoctorFinding[] = [{ code: "disk-low", severity: "medium", detail: "12 GB free" }];
export const HIGH_REPORT: DoctorFinding[] = [{ code: "token-in-env", severity: "high", detail: "a token is in the shell profile" }];
