import { Client } from "pg";

// Postgres LISTEN/NOTIFY across the app's replicas. A write commits its rows and sends `pg_notify(channel, payload)`
// in the same transaction, so the notification arrives only once the rows are readable; every replica keeps one
// listening connection and wakes its own subscribers. A notification only says "look again": a reader always reads
// what it has not sent from the table, so a notification lost while the connection was down delays an event and
// never loses one (each stream also looks again on a timer).

export const THREAD_CHANNEL = "agui_thread_events";
export const HUB_CHANNEL = "hub_deliveries";

type Listener = (payload: string) => void;

export class PgNotifier {
  private client: Client | null = null;
  private connecting: Promise<void> | null = null;
  private listeners = new Map<string, Set<Listener>>();
  private closed = false;
  private retry: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly connectionString: string,
    private readonly retryMs = 1000,
    private readonly maxRetryMs = 30_000,
  ) {}

  /** Resolves once the replica listens on every channel subscribed so far. */
  ready(): Promise<void> {
    if (this.client) return Promise.resolve();
    this.connecting ??= this.connect();
    return this.connecting;
  }

  private async connect(): Promise<void> {
    const client = new Client({ connectionString: this.connectionString });
    client.on("notification", (n) => {
      for (const l of this.listeners.get(n.channel) ?? []) {
        try {
          l(n.payload ?? "");
        } catch {
          // one subscriber's failure is its own
        }
      }
    });
    const lost = () => {
      if (this.client !== client) return;
      this.client = null;
      this.connecting = null;
      client.end().catch(() => {});
      if (this.closed) return;
      this.wake();
      this.reconnect(this.retryMs);
    };
    client.on("error", lost);
    client.on("end", lost);
    try {
      await client.connect();
      for (const channel of this.listeners.keys()) await client.query(`LISTEN ${ident(channel)}`);
      this.client = client;
    } catch (e) {
      this.connecting = null;
      client.end().catch(() => {});
      throw e;
    }
  }

  /** Everyone looks again: whatever was notified while the connection was down is in the tables. */
  private wake(): void {
    for (const set of this.listeners.values())
      for (const l of set) {
        try {
          l("");
        } catch {
          // one subscriber's failure is its own
        }
      }
  }

  /** Try to listen again after `delayMs`, doubling the delay up to `maxRetryMs` until it works or the notifier
   * closes; once it listens, everyone looks again for what was sent while it was down. */
  private reconnect(delayMs: number): void {
    if (this.closed) return;
    if (this.retry) clearTimeout(this.retry);
    this.retry = setTimeout(() => {
      this.retry = null;
      if (this.closed) return;
      this.ready().then(
        () => this.wake(),
        () => this.reconnect(Math.min(delayMs * 2, this.maxRetryMs)),
      );
    }, delayMs);
  }

  /** Call `listener` with each payload sent on `channel` until the returned function is called. */
  async subscribe(channel: string, listener: Listener): Promise<() => void> {
    let set = this.listeners.get(channel);
    const fresh = !set;
    if (!set) this.listeners.set(channel, (set = new Set()));
    set.add(listener);
    await this.ready();
    if (fresh && this.client) await this.client.query(`LISTEN ${ident(channel)}`);
    return () => {
      set.delete(listener);
    };
  }

  async close(): Promise<void> {
    this.closed = true;
    if (this.retry) clearTimeout(this.retry);
    const c = this.client;
    this.client = null;
    this.listeners.clear();
    await c?.end().catch(() => {});
  }
}

function ident(channel: string): string {
  if (!/^[a-z_][a-z0-9_]*$/.test(channel)) throw new Error(`bad channel name ${channel}`);
  return channel;
}

const g = globalThis as unknown as { __wsNotifiers?: Map<string, { url: string; notifier: PgNotifier }> };

/** The replica's one listening connection to an organization's database (each organization's notifications stay in
 * its own database). */
export function notifier(org: { slug: string; databaseUrl: string }): PgNotifier {
  const all = (g.__wsNotifiers ??= new Map());
  const held = all.get(org.slug);
  if (held && held.url === org.databaseUrl) return held.notifier;
  void held?.notifier.close();
  const fresh = { url: org.databaseUrl, notifier: new PgNotifier(org.databaseUrl) };
  all.set(org.slug, fresh);
  return fresh.notifier;
}
