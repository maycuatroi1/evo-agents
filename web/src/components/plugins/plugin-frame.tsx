"use client";

import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import type { Route } from "next";
import { useRouter, useSearchParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useTheme } from "next-themes";
import { useEffect, useMemo, useRef, useState } from "react";

import { notify } from "@/components/feedback/toast";

import { browserApi } from "@/lib/api/browser";
import { isApiError } from "@/lib/api/errors";
import { pluginOn } from "@/lib/plugin-pages";
import { type PluginPage, type ProjectPlugin, projectPluginQuery } from "@/lib/plugin-queries";
import { whoamiQuery } from "@/lib/queries";
import { cn } from "@/lib/utils";

import {
  allowedMethods,
  answer,
  BRIDGE,
  type BridgeContext,
  BridgeError,
  FRAME_HEIGHT,
  type Host,
  KIT,
  MAX_IN_FLIGHT,
  type PageLocation,
  readRequest,
  reply,
  type Theme,
} from "./bridge";
import { hubReader } from "./bridge-hub";

export const GRANT_FRESH_MS = 5_000;

export async function grantOf(client: QueryClient, project: string, name: string): Promise<readonly string[]> {
  try {
    const plugin = await client.fetchQuery({ ...projectPluginQuery(browserApi, project, name), staleTime: GRANT_FRESH_MS });
    return pluginOn(plugin) ? plugin.granted : [];
  } catch (error) {
    if (isApiError(error) && error.kind !== "network" && error.kind !== "server") return []; // removed, or no access
    throw new BridgeError("hub_unavailable", "the hub did not answer; try again shortly");
  }
}

export function PluginFrame({
  project,
  plugin,
  page,
  path = "",
  panel = false,
}: {
  project: string;
  plugin: ProjectPlugin;
  page: PluginPage;
  path?: string;
  panel?: boolean;
}) {
  const t = useTranslations("plugins.frame");
  const client = useQueryClient();
  const locale = useLocale();
  const router = useRouter();
  const search = useSearchParams();
  const { resolvedTheme } = useTheme();
  const { data: me } = useQuery(whoamiQuery(browserApi));
  const frame = useRef<HTMLIFrameElement>(null);
  const url = useRef(page.url ?? "");
  const [height, setHeight] = useState(panel ? 0 : FRAME_HEIGHT.initial);
  const theme: Theme = resolvedTheme === "dark" ? "dark" : "light";
  const searchText = search?.toString() ?? "";
  const location = useMemo<PageLocation>(
    () => ({ path, query: Object.fromEntries(new URLSearchParams(searchText)) }),
    [path, searchText],
  );

  // What the handler reads when a message arrives, kept current without adding and removing the listener each render.
  const latest = useRef({ plugin, me, locale, theme, location, router, t });
  useEffect(() => {
    latest.current = { plugin, me, locale, theme, location, router, t };
  });

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    const hub = hubReader(browserApi(), project, plugin.name);
    let inFlight = 0;
    const context = (): BridgeContext => {
      const { plugin: current, me: viewer, locale: lang, theme: shade } = latest.current;
      const role = viewer?.grants.find((grant) => grant.project === project)?.role ?? null;
      return {
        bridge: BRIDGE,
        project,
        plugin: current.name,
        page: page.name,
        viewer: { login: viewer?.login ?? "", role },
        locale: lang,
        theme: shade,
        methods: allowedMethods(current.granted),
        location: latest.current.location,
        kit: KIT,
      };
    };
    const host: Host = {
      context,
      // A page's own frame never gets less than its least height; a panel shrinks to nothing.
      resize: (next) => setHeight(panel ? next : Math.max(next, FRAME_HEIGHT.min)),
      minHeight: panel ? 0 : FRAME_HEIGHT.min,
      granted: () => grantOf(client, project, plugin.name),
      hub,
      navigate: (to) => latest.current.router.push(to as Route),
      toast: (text, tone) =>
        notify({ tone, text, description: latest.current.t("toastFrom", { plugin: latest.current.plugin.title }) }),
      // The sandbox has no allow-popups: a link out opens here, in the hub's page, with neither opener nor referrer.
      openLink: (href) => {
        window.open(href, "_blank", "noopener,noreferrer");
      },
    };
    const post = (message: unknown) => element.contentWindow?.postMessage(message, "*");

    const onMessage = (event: MessageEvent) => {
      // Only this frame's window, holding a document of an opaque origin: anything else is not the plugin's page.
      if (event.source === null || event.source !== element.contentWindow || event.origin !== "null") return;
      const request = readRequest(event.data);
      if (request === null) return;
      if ("error" in request) {
        post(reply(request.id, { error: request.error }));
        return;
      }
      if (inFlight >= MAX_IN_FLIGHT) {
        post(reply(request.id, { error: new BridgeError("busy", `at most ${MAX_IN_FLIGHT} requests at once`) }));
        return;
      }
      inFlight += 1;
      answer(request, host)
        .then((result) => post(reply(request.id, { result })))
        .catch((error: unknown) => post(reply(request.id, { error })))
        .finally(() => {
          inFlight -= 1;
        });
    };
    window.addEventListener("message", onMessage);
    if (!element.getAttribute("src")) element.setAttribute("src", url.current);
    return () => window.removeEventListener("message", onMessage);
  }, [client, project, plugin.name, page.name, panel]);

  useEffect(() => {
    frame.current?.contentWindow?.postMessage({ bridge: BRIDGE, event: "theme", theme }, "*");
  }, [theme]);

  // The first location is in the context; only a later one is news to the page.
  const shownLocation = useRef(location);
  useEffect(() => {
    if (shownLocation.current === location) return;
    shownLocation.current = location;
    frame.current?.contentWindow?.postMessage({ bridge: BRIDGE, event: "location", location }, "*");
  }, [location]);

  return (
    <iframe
      ref={frame}
      title={t("title", { page: page.title, plugin: plugin.title })}
      sandbox="allow-scripts allow-forms"
      referrerPolicy="no-referrer"
      loading="eager"
      className={panel ? cn("block w-full bg-transparent", height === 0 && "pointer-events-none invisible absolute inset-x-0") : "block w-full rounded-md border bg-card"}
      style={{ height }}
      aria-hidden={panel && height === 0 ? true : undefined}
      tabIndex={panel && height === 0 ? -1 : undefined}
      data-testid="plugin-frame"
      data-panel={panel ? (height === 0 ? "empty" : "shown") : undefined}
    />
  );
}
