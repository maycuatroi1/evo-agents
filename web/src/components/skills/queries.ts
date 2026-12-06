import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { projectHref } from "@/components/shell/nav";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type Skill = Schemas["Skill"];
export type SkillHistory = Schemas["SkillHistory"];
export type SkillVersion = Schemas["Version"];
export type BundleTicket = Schemas["BundleTicket"];
export type Audience = Skill["audience"];
export type SkillAudience = Schemas["SkillAudience"];

export type SkillPlace = { kind: "global" } | { kind: "project"; project: string };

function placeKey(place: SkillPlace): string {
  return place.kind === "project" ? `project:${place.project}` : "global";
}

export const skillKeys = {
  list: (place: SkillPlace) => ["skills", "list", placeKey(place)] as const,
  one: (place: SkillPlace, name: string) => ["skills", "one", placeKey(place), name] as const,
  blobStore: ["health", "blob-store"] as const,
};

export const skillsQuery = (api: ApiSource, place: SkillPlace) =>
  queryOptions({
    queryKey: skillKeys.list(place),
    queryFn: ({ signal }) => {
      const query =
        place.kind === "project" ? { scope: "project" as const, project: place.project } : { scope: "global" as const };
      return call(api().GET("/v1/skills", { params: { query }, signal }));
    },
  });

export const skillQuery = (api: ApiSource, place: SkillPlace, name: string) =>
  queryOptions({
    queryKey: skillKeys.one(place, name),
    queryFn: ({ signal }) =>
      place.kind === "project"
        ? call(
            api().GET("/v1/skills/projects/{project}/{name}", {
              params: { path: { project: place.project, name } },
              signal,
            }),
          )
        : call(api().GET("/v1/skills/global/{name}", { params: { path: { name } }, signal })),
  });

export function bundleTicket(api: ApiSource, place: SkillPlace, name: string, version: number) {
  const query = { version };
  return place.kind === "project"
    ? call(
        api().GET("/v1/skills/projects/{project}/{name}/bundle", {
          params: { path: { project: place.project, name }, query },
        }),
      )
    : call(api().GET("/v1/skills/global/{name}/bundle", { params: { path: { name }, query } }));
}

export async function setSkillAudience(api: ApiClient, name: string, audience: Audience): Promise<SkillAudience> {
  const headers = await csrfHeaders(api);
  return call(api.PUT("/v1/skills/global/{name}/audience", { params: { path: { name } }, body: { audience }, headers }));
}

export type BlobStoreState = "ok" | "unavailable" | "unconfigured" | "unknown";

export const blobStoreQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: skillKeys.blobStore,
    queryFn: async ({ signal }): Promise<BlobStoreState> => {
      try {
        const { data, error } = await api().GET("/v1/health", { signal });
        return (data ?? error)?.r2 ?? "unknown";
      } catch (cause) {
        if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
        return "unknown";
      }
    },
    staleTime: 60_000,
  });

export const SKILL_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;

export function skillsHref(place: SkillPlace): Route {
  return place.kind === "project" ? projectHref(place.project, "skills") : ("/skills" as Route);
}

export function skillHref(place: SkillPlace, name: string): Route {
  const segment = `skills/${encodeURIComponent(name)}`;
  return place.kind === "project" ? projectHref(place.project, segment) : (`/${segment}` as Route);
}
