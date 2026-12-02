/**
 * The bridge evo-plugin/1 between an isolated plugin's page and the hub (docs/plugins.md, Pages): the page, framed in
 * a sandbox with an opaque origin, posts requests to the web, and the web answers each one by calling the hub with the
 * viewer's own session, so the viewer's grant applies on top of the plugin's. A method opens only when the project
 * grants the plugin the permission it needs (METHODS) now: the web reads the plugin's grant again before such a call
 * (`Host.granted`), and the rest are refused with `not_granted` and never reach the hub. Each call names the plugin in
 * the header X-Evo-Plugin (PLUGIN_HEADER), and the hub checks it again against what the plugin may do in the project
 * as it arrives (evo_agents.hub.server.plugins.routes.bridge), so a page left open after its grant changed gets nothing more.
 * This module is the protocol without the DOM: what a message must be, which methods a grant opens, and what each one
 * asks of the hub (`HubReader`, which plugin-frame.tsx gives it).
 *
 * A request is `{bridge: "evo-plugin/1", id, method, params}`; the answer `{bridge, id, result}` or
 * `{bridge, id, error: {code, message, status?}}`. The web also posts `{bridge, event: "theme", theme}` when the
 * viewer's theme changes, and `{bridge, event: "location", location}` when the page's sub path or query changes.
 * `navigate`, `toast` and `openLink` act on the page around the frame: the first only to a page of a project
 * (/p/<project>/), this one or another, the second with the hub's own toast, the plugin named under its text, the third
 * to an https URL in a new tab. `route` carries a file both ways: a Blob (a File the page's input gave) as the body of
 * a write, which goes to the plugin's route with its type, and a route's image answer as a Blob (a blob: URL).
 */

import { httpsLink } from "@/lib/https-link";

export const BRIDGE = "evo-plugin/1";
export const PLUGIN_HEADER = "X-Evo-Plugin"; // names the plugin of every call the bridge makes to the hub
export const MAX_PARAMS_BYTES = 64 * 1024; // what one request may carry, as JSON
export const MAX_ROUTE_BODY_BYTES = 1024 * 1024;
export const MAX_ROUTE_FILE_BYTES = 16 * 1024 * 1024; // a Blob the page sends to its plugin's route, or gets back
export const MAX_IN_FLIGHT = 16; // requests of one page answered at once; more wait for none and are refused
export const FRAME_HEIGHT = { min: 240, max: 4000, initial: 560 };
export const KIT = 1; // the version of the UI kit the hub serves at /v1/plugin-ui/kit/<KIT>/ (evo-ui.css, evo-ui.js)
export const MAX_TOAST_CHARS = 500;
export const MAX_NAVIGATE_CHARS = 2048;
export const TOAST_TONES = ["info", "success", "error"] as const;
export type PluginToastTone = (typeof TOAST_TONES)[number];

export type ErrorCode =
  | "unsupported_bridge"
  | "invalid_request"
  | "unknown_method"
  | "not_granted"
  | "invalid_params"
  | "too_large"
  | "busy"
  | "hub_refused"
  | "hub_unavailable";

export class BridgeError extends Error {
  constructor(
    readonly code: ErrorCode,
    message: string,
    readonly status?: number,
  ) {
    super(message);
    this.name = "BridgeError";
  }
}

export type Theme = "light" | "dark";

/** Where the page is: the sub path after the page's name in the hub's URL ("" for none) and the URL's query. */
export type PageLocation = { path: string; query: Record<string, string> };

export type BridgeContext = {
  bridge: typeof BRIDGE;
  project: string;
  plugin: string;
  page: string;
  viewer: { login: string; role: string | null };
  locale: string;
  theme: Theme;
  methods: string[];
  location: PageLocation;
  kit: typeof KIT;
};

export type RouteMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
export type RouteCall = { method: RouteMethod; path: string; query: Record<string, string>; body?: unknown };
export type RouteAnswer = { status: number; body: unknown };

/** One call on the plugin's own records (docs/plugins.md, Records), which the hub answers by the viewer's grant. */
export type RecordsCall =
  | { op: "list"; collection: string; after?: string; limit: number }
  | { op: "get"; collection: string; key: string }
  | { op: "put"; collection: string; key: string; body: Record<string, unknown>; level?: string; audience?: "writer" | "everyone"; revision?: number }
  | { op: "delete"; collection: string; key: string; revision?: number };

/** What the methods ask of the hub, with the viewer's session; each rejects with the hub's refusal. */
export type HubReader = {
  runs: (query: { state?: string[]; limit: number; offset: number }) => Promise<unknown>;
  run: (id: number) => Promise<unknown>;
  plans: (query: { area?: "active" | "completed" }) => Promise<unknown>;
  plan: (id: string) => Promise<unknown>;
  memories: (query: { limit: number; cursor?: string }) => Promise<unknown>;
  route: (call: RouteCall) => Promise<RouteAnswer>;
  records: (call: RecordsCall) => Promise<unknown>;
};

export type Host = {
  context: () => BridgeContext;
  resize: (height: number) => void;
  /** The least height a page that shows something gets; FRAME_HEIGHT.min unless the frame is a panel of a slot. */
  minHeight?: number;
  /** What the project grants the plugin now, read again from the hub; nothing once it is not on there. */
  granted: () => Promise<readonly string[]>;
  hub: HubReader;
  /** Opens `to`, a path of the hub's web under /p/<any project>/ that `navigateTarget` checked, with the web's router. */
  navigate: (to: string) => void;
  /** Shows `text` as the hub's toast, naming the plugin. */
  toast: (text: string, tone: PluginToastTone) => void;
  /** Opens `url`, an https URL that `httpsLink` checked, in a new tab with noopener and noreferrer. */
  openLink: (url: string) => void;
};

export type BridgeRequest = { id: string | number; method: string; params: Record<string, unknown> };

/** The methods of evo-plugin/1 and the permission each needs; null for those every page has. */
export const METHODS = {
  context: null,
  resize: null,
  route: null,
  navigate: null,
  toast: null,
  openLink: null,
  "runs.list": "runs:read",
  "runs.get": "runs:read",
  "plans.list": "plans:read",
  "plans.get": "plans:read",
  "memories.list": "memories:read",
  "records.list": "records:use",
  "records.get": "records:use",
  "records.put": "records:use",
  "records.delete": "records:use",
} as const satisfies Record<string, string | null>;
export type Method = keyof typeof METHODS;

const RUN_STATES = new Set([
  ...["queued", "leased", "running", "interactive", "verifying", "waiting"],
  ...["review", "parked", "done", "failed", "lost", "cancelled"],
]);
const ROUTE_METHODS = new Set<string>(["GET", "POST", "PUT", "PATCH", "DELETE"]);
const ROUTE_PATH = /^[A-Za-z0-9._~!$&'()*+,;=:@-]+(\/[A-Za-z0-9._~!$&'()*+,;=:@-]+)*\/?$/;
const COLLECTION = /^[a-z][a-z0-9_-]{0,62}$/;
const RECORD_KEY = /^[A-Za-z0-9][A-Za-z0-9._~:@=+-]{0,199}$/;
const PLAN_ID = /^[a-z0-9][a-z0-9-]{0,99}$/;

function isMethod(name: string): name is Method {
  return Object.prototype.hasOwnProperty.call(METHODS, name);
}

/** The methods a page whose plugin holds `granted` may call, in METHODS' order. */
export function allowedMethods(granted: readonly string[]): Method[] {
  return (Object.keys(METHODS) as Method[]).filter((name) => {
    const needs = METHODS[name];
    return needs === null || granted.includes(needs);
  });
}

function bytesOf(value: unknown): number {
  try {
    return new TextEncoder().encode(JSON.stringify(value) ?? "").length;
  } catch {
    return Number.POSITIVE_INFINITY; // a cycle, a BigInt: nothing the hub could take
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * The request a message holds; null for a message that is not one of the bridge's (it is ignored), a BridgeError for
 * one that is but cannot be answered as asked, with the id to answer it under when it has one.
 */
export function readRequest(data: unknown): BridgeRequest | null | { id: string | number | null; error: BridgeError } {
  if (!isRecord(data) || typeof data.bridge !== "string" || !data.bridge.startsWith("evo-plugin/")) return null;
  const id = typeof data.id === "string" || typeof data.id === "number" ? data.id : null;
  if (data.bridge !== BRIDGE) {
    return { id, error: new BridgeError("unsupported_bridge", `this hub speaks ${BRIDGE}, not ${data.bridge}`) };
  }
  if (id === null || (typeof id === "string" && id.length > 100)) {
    return { id: null, error: new BridgeError("invalid_request", "a request needs an id, a string or a number") };
  }
  if (typeof data.method !== "string") {
    return { id, error: new BridgeError("invalid_request", "a request names its method") };
  }
  const params = data.params ?? {};
  if (!isRecord(params)) return { id, error: new BridgeError("invalid_params", "params is an object") };
  if (bytesOf(params) > MAX_PARAMS_BYTES) {
    return { id, error: new BridgeError("too_large", `params are at most ${MAX_PARAMS_BYTES / 1024} KiB as JSON`) };
  }
  return { id, method: data.method, params };
}

function intParam(params: Record<string, unknown>, key: string, fallback: number, min: number, max: number): number {
  const value = params[key];
  if (value === undefined) return fallback;
  if (typeof value !== "number" || !Number.isInteger(value) || value < min || value > max) {
    throw new BridgeError("invalid_params", `${key} is a whole number from ${min} to ${max}`);
  }
  return value;
}

function stringList(value: unknown, key: string, allowed: Set<string>): string[] | undefined {
  if (value === undefined) return undefined;
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string" || !allowed.has(item))) {
    throw new BridgeError("invalid_params", `${key} lists states of runs, such as running or done`);
  }
  return value as string[];
}

function nameParam(params: Record<string, unknown>, key: "collection" | "key", pattern: RegExp, what: string): string {
  const value = params[key];
  if (typeof value !== "string" || !pattern.test(value)) throw new BridgeError("invalid_params", `${key} is ${what}`);
  return value;
}

function revisionParam(params: Record<string, unknown>): number | undefined {
  return params.revision === undefined ? undefined : intParam(params, "revision", 0, 0, Number.MAX_SAFE_INTEGER);
}

function recordsCall(method: string, params: Record<string, unknown>): RecordsCall {
  const collection = nameParam(params, "collection", COLLECTION, "lowercase letters, digits, - and _, starting with a letter");
  const keyed = () => nameParam(params, "key", RECORD_KEY, "1 to 200 letters, digits or . _ ~ : @ = + -");
  switch (method) {
    case "records.list": {
      if (params.after !== undefined && typeof params.after !== "string") {
        throw new BridgeError("invalid_params", "after is a key");
      }
      return { op: "list", collection, after: params.after, limit: intParam(params, "limit", 50, 1, 200) };
    }
    case "records.get":
      return { op: "get", collection, key: keyed() };
    case "records.put": {
      const body = params.body;
      if (!isRecord(body)) throw new BridgeError("invalid_params", "body is an object");
      const { level, audience } = params;
      if (level !== undefined && typeof level !== "string") throw new BridgeError("invalid_params", "level is a level");
      if (audience !== undefined && audience !== "writer" && audience !== "everyone") {
        throw new BridgeError("invalid_params", "audience is writer or everyone");
      }
      return { op: "put", collection, key: keyed(), body, level, audience, revision: revisionParam(params) };
    }
    default:
      return { op: "delete", collection, key: keyed(), revision: revisionParam(params) };
  }
}

function routeCall(params: Record<string, unknown>): RouteCall {
  const method = params.method ?? "GET";
  if (typeof method !== "string" || !ROUTE_METHODS.has(method)) {
    throw new BridgeError("invalid_params", "method is GET, POST, PUT, PATCH or DELETE");
  }
  const path = params.path;
  if (typeof path !== "string" || !ROUTE_PATH.test(path) || path.split("/").some((part) => part === "." || part === "..")) {
    throw new BridgeError("invalid_params", "path is a path below the plugin's routes, such as hello or items/12");
  }
  const query = params.query ?? {};
  if (!isRecord(query) || Object.values(query).some((value) => typeof value !== "string")) {
    throw new BridgeError("invalid_params", "query maps names to strings");
  }
  if (params.body !== undefined && method === "GET") {
    throw new BridgeError("invalid_params", "a GET carries no body");
  }
  if (params.body instanceof Blob) {
    if (params.body.size > MAX_ROUTE_FILE_BYTES) {
      throw new BridgeError("too_large", `a file is at most ${MAX_ROUTE_FILE_BYTES / 1024 / 1024} MiB`);
    }
  } else if (bytesOf(params.body) > MAX_ROUTE_BODY_BYTES) {
    throw new BridgeError("too_large", `a body is at most ${MAX_ROUTE_BODY_BYTES / 1024 / 1024} MiB as JSON`);
  }
  return { method: method as RouteMethod, path, query: query as Record<string, string>, body: params.body };
}

/** A path under a project's pages, /p/<project>/, the project's name as the hub's admin.PROJECT_NAME takes it. */
const PROJECT_PAGES = /^\/p\/[a-z0-9][a-z0-9-]{0,99}\//;

/**
 * The path `to` names in the hub's web, normalised (`..` resolved, as a browser would), when it is a page of a
 * project: under /p/<project>/, with its query and fragment. The project may be another one than `project`, the one
 * framing the page; that page checks the viewer's access as it would for any visit, so a project the viewer cannot
 * read shows its 403 or not-found page. Anything else, another origin, a path outside /p/<project>/, is refused with
 * invalid_params, whose message names a page of `project` as the example.
 */
export function navigateTarget(to: unknown, project: string): string {
  const refused = new BridgeError(
    "invalid_params",
    `to is a path of a project's pages, such as /p/${encodeURIComponent(project)}/runs`,
  );
  if (typeof to !== "string" || to.length > MAX_NAVIGATE_CHARS || /[\\\u0000-\u001f\u007f]/.test(to)) throw refused;
  if (!PROJECT_PAGES.test(to)) throw refused;
  const base = "http://hub.invalid";
  let url: URL;
  try {
    url = new URL(to, base);
  } catch {
    throw refused;
  }
  if (url.origin !== base || !PROJECT_PAGES.test(url.pathname) || url.pathname.includes("//")) throw refused;
  return url.pathname + url.search + url.hash;
}

function toastParams(params: Record<string, unknown>): { text: string; tone: PluginToastTone } {
  const { text, tone = "info" } = params;
  if (typeof text !== "string" || text.trim() === "" || text.length > MAX_TOAST_CHARS) {
    throw new BridgeError("invalid_params", `text is what the toast says, 1 to ${MAX_TOAST_CHARS} characters`);
  }
  if (typeof tone !== "string" || !(TOAST_TONES as readonly string[]).includes(tone)) {
    throw new BridgeError("invalid_params", "tone is info, success or error");
  }
  return { text: text.trim(), tone: tone as PluginToastTone };
}

/**
 * The answer to `request` from a page of the plugin `host` serves; rejects with a BridgeError. A method that needs a
 * permission asks `host.granted()` first, so it goes by the grant of now, not by the one the page opened with.
 */
export async function answer(request: BridgeRequest, host: Host): Promise<unknown> {
  const { method, params } = request;
  if (!isMethod(method)) throw new BridgeError("unknown_method", `${BRIDGE} has no method ${method}`);
  const needs = METHODS[method];
  if (needs !== null && !(await host.granted()).includes(needs)) {
    const project = host.context().project;
    throw new BridgeError("not_granted", `${method} needs ${needs}, which project ${project} did not grant this plugin`);
  }
  switch (method) {
    case "context":
      return host.context();
    case "resize": {
      const height = params.height;
      if (typeof height !== "number" || !Number.isFinite(height)) {
        throw new BridgeError("invalid_params", "height is the page's height in CSS pixels");
      }
      // 0 (or less) says the page shows nothing: a panel of a slot then takes no room, a page's frame its least.
      const least = host.minHeight ?? FRAME_HEIGHT.min;
      const clamped = height <= 0 ? 0 : Math.round(Math.min(FRAME_HEIGHT.max, Math.max(least, height)));
      host.resize(clamped);
      return { height: clamped };
    }
    case "route":
      return host.hub.route(routeCall(params));
    case "navigate": {
      const to = navigateTarget(params.to, host.context().project);
      host.navigate(to);
      return { to };
    }
    case "toast": {
      const { text, tone } = toastParams(params);
      host.toast(text, tone);
      return { shown: true };
    }
    case "openLink": {
      const url = httpsLink(params.url);
      if (url === null) throw new BridgeError("invalid_params", "url is an https URL, such as https://example.com/");
      host.openLink(url);
      return { opened: true };
    }
    case "runs.list":
      return host.hub.runs({
        state: stringList(params.state, "state", RUN_STATES),
        limit: intParam(params, "limit", 20, 1, 50),
        offset: intParam(params, "offset", 0, 0, 100_000),
      });
    case "runs.get":
      if (params.id === undefined) throw new BridgeError("invalid_params", "id is the run's number");
      return host.hub.run(intParam(params, "id", 0, 1, Number.MAX_SAFE_INTEGER));
    case "records.list":
    case "records.get":
    case "records.put":
    case "records.delete":
      return host.hub.records(recordsCall(method, params));
    case "plans.list": {
      const area = params.area;
      if (area !== undefined && area !== "active" && area !== "completed") {
        throw new BridgeError("invalid_params", "area is active or completed");
      }
      return host.hub.plans({ area });
    }
    case "plans.get": {
      if (typeof params.id !== "string" || !PLAN_ID.test(params.id)) {
        throw new BridgeError("invalid_params", "id is a plan's id");
      }
      return host.hub.plan(params.id);
    }
    case "memories.list": {
      const cursor = params.cursor;
      if (cursor !== undefined && typeof cursor !== "string") throw new BridgeError("invalid_params", "cursor is a string");
      return host.hub.memories({ limit: intParam(params, "limit", 20, 1, 100), cursor });
    }
  }
}

/** The message that answers request `id`: its result, or the error it failed with. */
export function reply(id: string | number | null, outcome: { result: unknown } | { error: unknown }) {
  if ("result" in outcome) return { bridge: BRIDGE, id, result: outcome.result ?? null };
  const error = outcome.error;
  if (error instanceof BridgeError) {
    return { bridge: BRIDGE, id, error: { code: error.code, message: error.message, status: error.status } };
  }
  return { bridge: BRIDGE, id, error: { code: "hub_unavailable", message: "the hub did not answer" } };
}
