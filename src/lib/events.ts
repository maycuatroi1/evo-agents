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

const g = globalThis as unknown as { __wsBus?: EventBus };
export const bus: EventBus = (g.__wsBus ??= new EventBus());
