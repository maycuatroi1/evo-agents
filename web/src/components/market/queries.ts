import { queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { call } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { pluginKeys } from "@/lib/plugin-queries";
import type { ApiSource } from "@/lib/queries";

export type MarketList = components["schemas"]["MarketList"];
export type MarketPlugin = components["schemas"]["MarketPlugin"];
export type MarketPluginDetail = components["schemas"]["MarketPluginDetail"];
export type MarketStatus = MarketPlugin["status"];
export type MarketSource = components["schemas"]["MarketSource"];
export type MarketSources = components["schemas"]["MarketSources"];
export type PluginPublisher = components["schemas"]["PluginPublisher"];
export type Purchase = components["schemas"]["Purchase"];
export type Purchases = components["schemas"]["Purchases"];
export type Bought = components["schemas"]["Bought"];
export type SellerInfo = components["schemas"]["SellerInfo"];
export type Listing = components["schemas"]["Listing"];
export type SellerOrder = components["schemas"]["Order"];
export type Revenue = components["schemas"]["Revenue"];
export type RevenueLine = components["schemas"]["RevenueLine"];

export const marketKeys = {
  all: ["market"] as const,
  list: ["market", "list"] as const,
  catalog: (project: string | null) => ["market", "list", project] as const,
  one: (source: number, plugin: string) => ["market", "one", source, plugin] as const,
  sources: ["market", "sources"] as const,
  licenses: ["market", "licenses"] as const,
};

export const sellerKeys = {
  all: ["seller"] as const,
  info: ["seller", "info"] as const,
  listings: ["seller", "listings"] as const,
  orders: ["seller", "orders"] as const,
  revenue: (month: string) => ["seller", "revenue", month] as const,
};

export const marketQuery = (api: ApiSource, project: string | null = null) =>
  queryOptions({
    queryKey: marketKeys.catalog(project),
    queryFn: ({ signal }) => call(api().GET("/v1/market", { params: { query: project ? { project } : {} }, signal })),
  });

export const marketPluginQuery = (api: ApiSource, source: number, plugin: string) =>
  queryOptions({
    queryKey: marketKeys.one(source, plugin),
    queryFn: ({ signal }) =>
      call(api().GET("/v1/market/{source}/{plugin}", { params: { path: { source, plugin } }, signal })),
  });

export const marketSourcesQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: marketKeys.sources,
    queryFn: ({ signal }) => call(api().GET("/v1/market/sources", { signal })),
  });

export const trustedPublishersQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: pluginKeys.publishers,
    queryFn: ({ signal }) => call(api().GET("/v1/plugin-publishers", { signal })),
  });

export const licensesQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: marketKeys.licenses,
    queryFn: ({ signal }) => call(api().GET("/v1/market/licenses", { signal })),
  });

export const sellerInfoQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: sellerKeys.info,
    queryFn: ({ signal }) => call(api().GET("/v1/seller", { signal })),
  });

export const sellerListingsQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: sellerKeys.listings,
    queryFn: ({ signal }) => call(api().GET("/v1/seller/listings", { signal })),
  });

export const sellerOrdersQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: sellerKeys.orders,
    queryFn: ({ signal }) => call(api().GET("/v1/seller/orders", { signal })),
  });

export const revenueQuery = (api: ApiSource, month: string) =>
  queryOptions({
    queryKey: sellerKeys.revenue(month),
    queryFn: ({ signal }) => call(api().GET("/v1/seller/revenue", { params: { query: { month } }, signal })),
  });

export function marketHref(): Route {
  return "/market";
}

export function marketPluginHref(source: number, plugin: string): Route {
  return `/market/${source}/${encodeURIComponent(plugin)}` as Route;
}

export function adminMarketHref(): Route {
  return "/admin/market";
}

export function sellerHref(): Route {
  return "/admin/market/seller" as Route;
}

export function storePluginHref(name: string): Route {
  return `/admin/plugins/${encodeURIComponent(name)}` as Route;
}
