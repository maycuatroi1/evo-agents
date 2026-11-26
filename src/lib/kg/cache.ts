// A small TTL cache on the BFF side for the hub's kg tools: a kg_search can take about two seconds, and the Graph
// screen asks the same things again (a node clicked twice, the same question after a filter). Entries are keyed by
// the caller's login, so one person's answer, which their clearance shaped, is never served to another. A call
// already on its way is shared rather than sent twice.

export interface CacheOptions {
  ttlMs?: number;
  max?: number;
  now?: () => number;
}

export class TtlCache<V> {
  private readonly entries = new Map<string, { at: number; value: V }>();
  private readonly flying = new Map<string, Promise<V>>();
  private readonly ttl: number;
  private readonly max: number;
  private readonly now: () => number;

  constructor(opts: CacheOptions = {}) {
    this.ttl = opts.ttlMs ?? 60_000;
    this.max = opts.max ?? 500;
    this.now = opts.now ?? Date.now;
  }

  get(key: string): V | undefined {
    const hit = this.entries.get(key);
    if (!hit) return undefined;
    if (this.now() - hit.at > this.ttl) {
      this.entries.delete(key);
      return undefined;
    }
    // Most recently used goes last, so the oldest is evicted first.
    this.entries.delete(key);
    this.entries.set(key, hit);
    return hit.value;
  }

  set(key: string, value: V): void {
    this.entries.delete(key);
    this.entries.set(key, { at: this.now(), value });
    while (this.entries.size > this.max) this.entries.delete(this.entries.keys().next().value!);
  }

  /** The cached value, else the one `load` gives (shared with a call already loading it). A failure is not kept. */
  async through(key: string, load: () => Promise<V>): Promise<{ value: V; cached: boolean }> {
    const hit = this.get(key);
    if (hit !== undefined) return { value: hit, cached: true };
    const pending = this.flying.get(key);
    if (pending) return { value: await pending, cached: true };
    const p = load();
    this.flying.set(key, p);
    try {
      const value = await p;
      this.set(key, value);
      return { value, cached: false };
    } finally {
      this.flying.delete(key);
    }
  }

  /** Forget the entries whose key matches: after a sync the graph they answered changed. */
  dropWhere(match: (key: string) => boolean): void {
    for (const key of [...this.entries.keys()]) if (match(key)) this.entries.delete(key);
  }

  clear(): void {
    this.entries.clear();
  }

  get size(): number {
    return this.entries.size;
  }
}

/** The key of one tool call: who asked, on which project, which tool with which arguments. */
export function toolKey(login: string, project: string, tool: string, args: Record<string, unknown>): string {
  const sorted = Object.fromEntries(Object.entries(args).sort(([a], [b]) => a.localeCompare(b)));
  return `${login.toLowerCase()}\n${project}\n${tool}\n${JSON.stringify(sorted)}`;
}
