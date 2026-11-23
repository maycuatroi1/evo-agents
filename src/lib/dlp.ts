import type { Inspection } from "./dlp-kinds";
import { HubError } from "./hub";

// The prompt composer's DLP step: every text the desk sends out, to a hub task run or to an AI connector, goes
// through the project's policy on the hub first (POST /v1/projects/{p}/dlp/inspect). What leaves is the text the
// hub gives back: redacted in mode redact; in mode block a match stops the dispatch here.

export { KIND_LABELS, type DlpKind, type Inspection } from "./dlp-kinds";

/** Calls the hub as the signed-in person: path and init in, the hub's answer out. */
export type HubCall = (path: string, init: RequestInit) => Promise<Response>;

export async function inspectText(hub: HubCall, project: string, text: string): Promise<Inspection> {
  const res = await hub(`/v1/projects/${encodeURIComponent(project)}/dlp/inspect`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  if (!res.ok) throw new HubError(res.status, `the hub refused the DLP inspection (${res.status})`);
  return (await res.json()) as Inspection;
}

export type Guarded<R> =
  | { status: "blocked"; inspection: Inspection }
  | { status: "sent"; inspection: Inspection; result: R };

/** Inspect, then send the text the policy lets out; a block never reaches `send`. An inspection that fails throws:
 * nothing leaves without one. */
export async function dispatchInspected<R>(
  hub: HubCall,
  project: string,
  text: string,
  send: (cleared: string) => Promise<R>,
): Promise<Guarded<R>> {
  const inspection = await inspectText(hub, project, text);
  if (inspection.blocked) return { status: "blocked", inspection };
  return { status: "sent", inspection, result: await send(inspection.text) };
}
