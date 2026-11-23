import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { BrainParseError, brainHash, docSlug, parseBrain, planSync, renderBrain, type Brain, type SyncState } from "./document";

// Two-way sync of a space's brain with the hub's knowledge graph, through the hub's docs feature: the brain is the
// document brand-brain-<space> of the space's hub project, which the graph reads as a Document node. A push saves
// the next version with base_version, so it never writes over an edit made on the hub; a pull parses the hub's
// latest version back into the five layers, the banned terms and the standards.

export const DOC_ROUTE = "/v1/x/docs/{project}/documents/{slug}";

export type SyncOutcome =
  | { action: "none" | "push" | "pull"; version: number; hash: string; brain: Brain }
  | { action: "conflict"; message: string; hubVersion: number | null }
  | { action: "unavailable"; route: string; status: number; message: string };

export type Prefer = "hub" | "workspace";

function docPath(project: string, space: string) {
  return `/v1/x/docs/${encodeURIComponent(project)}/documents/${docSlug(space)}`;
}

function unavailable(method: string, status: number): SyncOutcome {
  return {
    action: "unavailable",
    route: `${method} ${DOC_ROUTE}`,
    status,
    message:
      status === 403
        ? "the hub refuses this session on its docs route; the brain stays here and syncs once the hub takes it"
        : "the hub's docs feature is off for this project; the brain stays here",
  };
}

export async function syncBrain(
  hub: HubCall,
  project: string,
  space: string,
  local: Brain,
  state: SyncState,
  prefer?: Prefer,
): Promise<SyncOutcome> {
  const path = docPath(project, space);
  const got = await hub(path, { method: "GET" });
  let remote: { version: number; brain: Brain | null; hash: string } | null = null;
  if (got.status === 404) {
    // No document yet, or the docs feature is off: the push below tells the two apart.
  } else if (got.status === 403) {
    return unavailable("GET", 403);
  } else if (!got.ok) {
    throw new HubError(got.status, `the hub refused the brain document (${got.status})`);
  } else {
    const doc = (await got.json()) as { latest_version: number; shown: { body: string } };
    let brain: Brain | null = null;
    try {
      // The space's name is the workspace's: a title edited on the hub is not a change of the brain.
      brain = { ...parseBrain(doc.shown.body), name: local.name };
    } catch (e) {
      if (!(e instanceof BrainParseError)) throw e;
    }
    remote = { version: doc.latest_version, brain, hash: brain ? brainHash(brain) : `unparsed:${doc.latest_version}` };
  }

  const localHash = brainHash(local);
  let action = planSync(state, localHash, remote);
  if (remote && !remote.brain && action === "pull") action = "conflict";
  if (action === "conflict" && prefer) action = prefer === "hub" && remote?.brain ? "pull" : "push";

  if (action === "conflict") {
    return {
      action,
      hubVersion: remote?.version ?? null,
      message: remote?.brain
        ? "the brain changed here and on the hub since the last sync: choose which side wins"
        : "the hub's document is not a brain this app can read: push to replace it",
    };
  }
  if (action === "none") return { action, version: remote!.version, hash: localHash, brain: local };
  if (action === "pull") return { action, version: remote!.version, hash: remote!.hash, brain: remote!.brain! };

  const put = await hub(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: `Brand brain: ${local.name}`,
      body: renderBrain(local),
      summary: "synced from the creative workspace",
      base_version: remote?.version ?? 0,
    }),
  });
  if (put.status === 409) {
    return { action: "conflict", hubVersion: remote?.version ?? null, message: "the hub's document moved during the sync: sync again" };
  }
  if (put.status === 403 || put.status === 404) return unavailable("PUT", put.status);
  if (!put.ok) throw new HubError(put.status, `the hub refused the brain document (${put.status})`);
  const saved = (await put.json()) as { version: number };
  return { action: "push", version: saved.version, hash: localHash, brain: local };
}
