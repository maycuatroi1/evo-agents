import { randomBytes } from "node:crypto";

import { call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { type Account, bearerClient, machineToken } from "./hub";

export type ProviderAccountWrite = components["schemas"]["ProviderAccountWrite"];

export const GOOD_KEY = "e2e-good-";
export const FAKE_MODELS = ["fake-large", "fake-small", "fake-coder"];

export function providerKey(good = true): string {
  return `${good ? GOOD_KEY : "e2e-bad-"}${randomBytes(12).toString("hex")}`;
}

export async function putProviderByApi(account: Account, name: string, body: ProviderAccountWrite) {
  const api = bearerClient(await machineToken(account));
  return call(api.PUT("/v1/provider-accounts/{name}", { params: { path: { name } }, body }));
}

export async function providersOf(account: Account) {
  const api = bearerClient(await machineToken(account));
  return call(api.GET("/v1/provider-accounts"));
}
