import { SAFE_METHODS, sameOrigin } from "./same-origin";

// What the browser may reach on the hub through the BFF. The hub's own auth, admin and worker routes stay closed.
const ALLOWED = [
  /^\/v1\/chats(\/|$)/,
  /^\/v1\/me\/chat-agents$/,
  /^\/v1\/projects\/[a-z0-9][a-z0-9-]*\/(task-runs|runs|dlp\/inspect|dlp-policy|outputs)(\/|$)/,
];

export type Verdict = { ok: true; path: string } | { ok: false; status: number; error: string };

export function checkProxy(req: Request, segments: string[], search: string): Verdict {
  if (segments.some((s) => s === ".." || s === "." || s.includes("\\") || s === "")) {
    return { ok: false, status: 400, error: "bad path" };
  }
  const path = `/v1/${segments.join("/")}`;
  if (!ALLOWED.some((r) => r.test(path))) return { ok: false, status: 404, error: "not exposed" };
  if (!SAFE_METHODS.has(req.method) && !sameOrigin(req)) {
    return { ok: false, status: 403, error: "cross-origin write refused" };
  }
  return { ok: true, path: path + search };
}
