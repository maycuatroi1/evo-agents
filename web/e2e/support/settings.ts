import { type ApiClient, call } from "../../src/lib/api/client";
import type { components } from "../../src/lib/api/schema";

import { ADMIN_ACCOUNT, bearerClient, machineToken } from "./hub";

type SettingsWrite = components["schemas"]["SettingsWrite"];

let admin: Promise<ApiClient> | null = null;

function api(): Promise<ApiClient> {
  admin ??= machineToken(ADMIN_ACCOUNT).then(bearerClient);
  return admin;
}

export async function setFeatures(project: string | null, body: Omit<SettingsWrite, "if_version">) {
  const client = await api();
  const write = { values: {}, unset: [], ...body };
  return project === null
    ? call(client.POST("/v1/admin/features", { body: write }))
    : call(client.POST("/v1/admin/projects/{project}/features", { params: { path: { project } }, body: write }));
}

export async function clearHubSettings(): Promise<void> {
  const client = await api();
  const features = await call(client.GET("/v1/admin/features"));
  if (Object.keys(features.values).length) await setFeatures(null, { unset: Object.keys(features.values) });
  const branding = await call(client.GET("/v1/admin/branding"));
  const fields = Object.keys(branding.values);
  if (fields.length) await call(client.POST("/v1/admin/branding", { body: { values: {}, unset: fields } }));
}

export const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);
