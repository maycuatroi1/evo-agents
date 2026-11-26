import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { docHash, renderDoc, type CreativeDoc } from "./typed";

// Writes the workspace's typed documents into the enterprise's hub project through the docs feature. The app is
// the source of truth for these documents: a document whose rendering did not change since the last sync is not
// written; one that did is saved as the next version with base_version, and when the hub's copy moved (409, an edit
// on the hub or a sync running beside this one) the latest version is read and the write tried once more.

export const DOC_ROUTE = "/v1/x/docs/{project}/documents/{slug}";

/** What the store knows of a document from the last sync. */
export interface Known {
  hash: string;
  version: number;
}

export type DocOutcome =
  | { slug: string; action: "unchanged"; version: number; hash: string }
  | { slug: string; action: "written"; version: number; hash: string; created: boolean }
  | { slug: string; action: "failed"; status: number; message: string };

export type SyncResult =
  | { status: "done"; outcomes: DocOutcome[] }
  | { status: "unavailable"; route: string; code: number; message: string; outcomes: DocOutcome[] };

function docPath(project: string, slug: string) {
  return `/v1/x/docs/${encodeURIComponent(project)}/documents/${slug}`;
}

async function latestVersion(hub: HubCall, project: string, slug: string): Promise<number> {
  const res = await hub(docPath(project, slug), { method: "GET" });
  if (res.status === 404) return 0;
  if (!res.ok) throw new HubError(res.status, `the hub refused the document ${slug} (${res.status})`);
  return ((await res.json()) as { latest_version: number }).latest_version;
}

async function put(hub: HubCall, project: string, doc: CreativeDoc, base: number): Promise<Response> {
  return hub(docPath(project, doc.slug), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: doc.title,
      body: renderDoc(doc),
      format: "markdown",
      summary: "synced from the creative workspace",
      base_version: base,
    }),
  });
}

/** Write one document: skipped when unchanged, retried once on a version conflict. */
export async function syncDoc(hub: HubCall, project: string, doc: CreativeDoc, known: Known | undefined): Promise<DocOutcome> {
  const hash = docHash(doc);
  if (known && known.hash === hash) return { slug: doc.slug, action: "unchanged", version: known.version, hash };
  let res = await put(hub, project, doc, known?.version ?? 0);
  if (res.status === 409) res = await put(hub, project, doc, await latestVersion(hub, project, doc.slug));
  if (!res.ok) {
    return { slug: doc.slug, action: "failed", status: res.status, message: `the hub refused the document (${res.status})` };
  }
  const saved = (await res.json()) as { version: number; created?: boolean };
  return { slug: doc.slug, action: "written", version: saved.version, hash, created: Boolean(saved.created) };
}

/** Write every document in turn. A 403 or 404 on the docs route (the session lacks the grant, or the feature is off
 * for the project) stops the sync: the documents stay in the workspace until the hub takes them. */
export async function syncDocs(
  hub: HubCall,
  project: string,
  docs: CreativeDoc[],
  known: Map<string, Known>,
  onOutcome?: (doc: CreativeDoc, outcome: DocOutcome) => Promise<void> | void,
): Promise<SyncResult> {
  const outcomes: DocOutcome[] = [];
  for (const doc of docs) {
    const outcome = await syncDoc(hub, project, doc, known.get(doc.slug));
    outcomes.push(outcome);
    if (outcome.action === "failed" && (outcome.status === 403 || outcome.status === 404)) {
      return {
        status: "unavailable",
        route: `PUT ${DOC_ROUTE}`,
        code: outcome.status,
        message:
          outcome.status === 403
            ? "the hub refuses this session on its docs route; the graph documents stay here"
            : "the hub's docs feature is off for this project; the graph documents stay here",
        outcomes,
      };
    }
    await onOutcome?.(doc, outcome);
  }
  return { status: "done", outcomes };
}
