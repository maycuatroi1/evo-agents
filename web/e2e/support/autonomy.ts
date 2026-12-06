import { type ApiClient, call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { type Account, ADMIN_ACCOUNT, bearerClient, machineToken } from "./hub";
import { seatByApi, unitByApi } from "./org";

type PrefSet = components["schemas"]["PrefSet"];

async function apiAs(account: Account): Promise<ApiClient> {
  return bearerClient(await machineToken(account));
}

export async function ceilingOver(login: string, level: "A1" | "A2" | "A3", prefix = "auto-lab"): Promise<string> {
  const slug = await unitByApi(prefix);
  await seatByApi({ unit: slug, role: "member", login, primary: true });
  const admin = await apiAs(ADMIN_ACCOUNT);
  await call(admin.PUT("/v1/org/ceilings", { body: { unit: slug, level, note: "Trial period" } }));
  return slug;
}

export async function prefByApi(account: Account, body: Omit<PrefSet, "reset"> & { reset?: boolean }): Promise<void> {
  await call((await apiAs(account)).PUT("/v1/autonomy/prefs", { body: { reset: false, ...body } }));
}

export async function stopOwnByApi(account: Account, { lift = false, reason }: { lift?: boolean; reason?: string } = {}): Promise<void> {
  const api = await apiAs(account);
  const body = { scope: "login" as const, login: account.login, reason: lift ? undefined : reason };
  await call(lift ? api.POST("/v1/autonomy/stops/lift", { body }) : api.POST("/v1/autonomy/stops", { body }));
}
