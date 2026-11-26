import { SAFE_METHODS, sameOrigin } from "./same-origin";

// What the browser may reach on the hub through the BFF. The hub's own auth, admin and worker routes stay closed.
// `runs` covers a run, its events (`/events`, `/stream`), its trace (`/tool-stats`), its cancel and its messages; a
// crew's agent profiles are read only, since the operations command (`pnpm crew:sync`) is what writes them. The
// Curator's history (its search, sessions and clusters) is read only too.
const ALLOWED: { path: RegExp; methods?: ReadonlySet<string> }[] = [
  { path: /^\/v1\/chats(\/|$)/ },
  { path: /^\/v1\/me\/chat-agents$/ },
  { path: /^\/v1\/projects\/[a-z0-9][a-z0-9-]*\/(task-runs|runs|dlp\/inspect|dlp-policy|outputs)(\/|$)/ },
  { path: /^\/v1\/projects\/[a-z0-9][a-z0-9-]*\/agents(\/[a-z0-9][a-z0-9-]*)?$/, methods: SAFE_METHODS },
  // The language connectors: the hub's model catalog and the models a project may run, read only. Provider
  // accounts and their keys stay on the hub (`evo-agents hub provider-account`).
  { path: /^\/v1\/model-catalog$/, methods: SAFE_METHODS },
  { path: /^\/v1\/projects\/[a-z0-9][a-z0-9-]*\/runnable-models$/, methods: SAFE_METHODS },
  // The Graph screen's reads of the enterprise graph, as the signed-in person: the read tools only, never kg_propose.
  { path: /^\/v1\/kg\/[a-z0-9][a-z0-9-]*\/tools\/kg_(search|context|node|path)$/, methods: new Set(["POST"]) },
  { path: /^\/v1\/projects\/[a-z0-9][a-z0-9-]*\/curator\/history(\/(search|sessions|clusters))?$/, methods: SAFE_METHODS },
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
  const rule = ALLOWED.find((r) => r.path.test(path));
  if (!rule) return { ok: false, status: 404, error: "not exposed" };
  if (rule.methods && !rule.methods.has(req.method)) return { ok: false, status: 405, error: "read only" };
  if (!SAFE_METHODS.has(req.method) && !sameOrigin(req)) {
    return { ok: false, status: 403, error: "cross-origin write refused" };
  }
  return { ok: true, path: path + search };
}
