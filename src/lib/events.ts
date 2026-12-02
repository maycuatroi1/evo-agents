// A small in-process bus: the webhook receiver publishes a hub event, the browser's SSE route fans it out.
export interface HubEvent {
  id: string;
  event: string;
  project: string;
  created_at: string;
  data: Record<string, unknown>;
}

type Listener = (event: HubEvent) => void;

export class EventBus {
  private listeners = new Set<Listener>();
  private seen = new Map<string, number>();

  /** False when the delivery was already seen: the hub repeats a delivery's id on every try. */
  publish(event: HubEvent, now = Date.now()): boolean {
    for (const [id, at] of this.seen) if (now - at > 3_600_000) this.seen.delete(id);
    if (this.seen.has(event.id)) return false;
    this.seen.set(event.id, now);
    for (const l of this.listeners) l(event);
    return true;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

const g = globalThis as unknown as { __wsOrgBuses?: Map<string, EventBus> };

/** An organization's bus: its browsers hear the hub events delivered to its own database and no other's. */
export function orgBus(slug: string): EventBus {
  const all = (g.__wsOrgBuses ??= new Map());
  let b = all.get(slug);
  if (!b) all.set(slug, (b = new EventBus()));
  return b;
}

/** What a brand space's browsers get of a hub event: only events of the space's own hub project, and only the
 * event's kind and the ids it names. The payload stays here, since the hub's own routes decide who reads it; the
 * page fetches what it needs through them. */
export function forSpace(event: HubEvent, hubProject: string | null): { id: string; event: string; created_at: string; ids: Record<string, string | number> } | null {
  if (!hubProject || event.project !== hubProject) return null;
  const ids: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(event.data)) {
    if ((k === "id" || k.endsWith("_id")) && (typeof v === "number" || (typeof v === "string" && v.length <= 80))) ids[k] = v;
  }
  return { id: event.id, event: event.event, created_at: event.created_at, ids };
}
