import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";

import type { NamedGraphUpdate } from "./types";

export const DEFAULT_GRAPH = "default";
export const GRAPH_NAME = /^[a-z0-9][a-z0-9._-]{0,62}$/;
export const MAX_GRAPH_DESCRIPTION = 500;

export function parseGraph(value: string | string[] | null | undefined): string {
  const text = (Array.isArray(value) ? value[0] : value)?.trim() ?? "";
  return text !== DEFAULT_GRAPH && GRAPH_NAME.test(text) ? text : "";
}

export function validGraphName(name: string): boolean {
  return name !== DEFAULT_GRAPH && GRAPH_NAME.test(name);
}

export function toggled(sources: readonly string[], source: string): string[] {
  return sources.includes(source) ? sources.filter((s) => s !== source) : [...sources, source];
}

export async function createGraph(
  api: ApiClient,
  project: string,
  body: { name: string; sources: string[]; description: string },
) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/kg/{project}/graphs", { params: { path: { project } }, body, headers }));
}

export async function updateGraph(api: ApiClient, project: string, name: string, body: NamedGraphUpdate) {
  const headers = await csrfHeaders(api);
  return call(api.PATCH("/v1/kg/{project}/graphs/{name}", { params: { path: { project, name } }, body, headers }));
}

export async function deleteGraph(api: ApiClient, project: string, name: string) {
  const headers = await csrfHeaders(api);
  return call(api.DELETE("/v1/kg/{project}/graphs/{name}", { params: { path: { project, name } }, headers }));
}
