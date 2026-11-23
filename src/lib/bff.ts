import { SAFE_METHODS, sameOrigin } from "./same-origin";

// What the browser may reach on the hub through the BFF. The hub's own auth, admin and worker routes stay closed.
const ALLOWED = [
  /^\/v1\/chats(\/|$)/,
  /^\/v1\/me\/chat-agents$/,
  /^\/v1\/projects\/[a-z0-9][a-z0-9-]*\/(task-runs|runs|dlp\/inspect|dlp-policy|outputs)(\/|$)/,
];

export type Verdict = { ok: true; path: string } | { ok: false; status: number; error: string };

function safeSegment(raw: string): boolean {
  if (raw === "") return false;
  let decoded: string;
  try {
    decoded = decodeURIComponent(raw);
  } catch {
    return false;
  }
  for (const s of [raw, decoded]) {
    if (/[/?#%\\]/.test(s) || s === ".." || s === ".") return false;
  }
  return true;
}

export function checkProxy(req: Request, segments: string[], search: string): Verdict {
  if (segments.some((s) => !safeSegment(s))) return { ok: false, status: 400, error: "bad path" };
  const path = `/v1/${segments.join("/")}`;
  // The hub must read back exactly the path that was checked: no dot-segment or slash may hide in a segment.
  if (new URL(path, "http://hub.invalid").pathname !== path) return { ok: false, status: 400, error: "bad path" };
  if (!ALLOWED.some((r) => r.test(path))) return { ok: false, status: 404, error: "not exposed" };
  if (!SAFE_METHODS.has(req.method) && !sameOrigin(req)) {
    return { ok: false, status: 403, error: "cross-origin write refused" };
  }
  return { ok: true, path: path + search };
}
