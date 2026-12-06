import { queryOptions } from "@tanstack/react-query";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";

type Schemas = components["schemas"];
export type Branding = Schemas["Branding"];
export type BrandingColors = Schemas["BrandingColors"];
export type Features = Schemas["Features"];

export const FEATURE_IDS = ["chats", "curator", "kg", "market", "seller", "canvas", "srs", "tasks", "docs"] as const;
export type FeatureId = (typeof FEATURE_IDS)[number];

export const BRAND_TOKENS = ["brand", "brand-hover", "brand-soft", "on-brand"] as const;
export type BrandToken = (typeof BRAND_TOKENS)[number];
export const THEMES = ["light", "dark"] as const;
export type Theme = (typeof THEMES)[number];

export const settingsKeys = {
  branding: ["hub", "branding"] as const,
  features: ["hub", "features"] as const,
};

export const brandingQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: settingsKeys.branding,
    queryFn: ({ signal }) => call(api().GET("/v1/branding", { signal })),
  });

export const featuresQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: settingsKeys.features,
    queryFn: ({ signal }) => call(api().GET("/v1/features", { signal })),
  });

export function featureOn(features: Features | undefined, id: FeatureId | undefined, project?: string | null): boolean {
  if (!features || !id) return true;
  const state = features.features.find((feature) => feature.id === id);
  if (project && state?.layers.includes("project")) {
    const own = features.projects.find((entry) => entry.project === project)?.values[id];
    if (own !== undefined) return own;
  }
  return state?.enabled ?? true;
}

const HEX = /^#[0-9a-f]{6}$/i;

function themeRule(selector: string, tokens: Record<string, string> | undefined): string {
  const declarations = BRAND_TOKENS.flatMap((token) => {
    const color = tokens?.[token];
    return color && HEX.test(color) ? [`--${token}:${color.toLowerCase()}`] : [];
  });
  return declarations.length ? `${selector}{${declarations.join(";")}}` : "";
}

export function brandingCss(colors: BrandingColors | undefined | null): string {
  return themeRule("html:root:not(.dark)", colors?.light) + themeRule("html.dark", colors?.dark);
}
