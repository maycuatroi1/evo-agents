import type { HubCall } from "../dlp";
import { HubError } from "../hub";
import { TtlCache, toolKey } from "./cache";

// The hub's kg tools, called as the signed-in person (POST /v1/kg/{project}/tools/{tool}): what comes back is what
// their clearance and audience let them read, so every answer is cached under their login only.

export const KG_TOOL_ROUTE = "/v1/kg/{project}/tools/{tool}";
export type KgTool = "kg_search" | "kg_context" | "kg_node" | "kg_path";

export interface KgLabel {
  level: string;
  location?: string;
  integrity?: string;
  audience?: string[];
}

export interface KgNode {
  id: string;
  kind: string;
  name?: string;
  status?: string;
  conf?: number;
  label?: KgLabel | null;
  props?: Record<string, unknown>;
  aliases?: string[];
  /** Above the reader's clearance: only id, kind and label are known. */
  locked?: boolean;
}

export interface KgEdge {
  src: string;
  rel: string;
  dst: string;
  status?: string;
}

export interface KgNodeAnswer {
  node: KgNode;
  out: { rel: string; node: string; kind: string; name?: string; status?: string }[];
  in: { rel: string; node: string; kind: string; name?: string; status?: string }[];
}

export class KgToolError extends Error {
  constructor(
    readonly tool: KgTool,
    message: string,
  ) {
    super(message);
  }
}

/** One kg event of an answer: the tool, how long it took, whether the cache answered it. */
export interface KgCall {
  tool: KgTool;
  args: Record<string, unknown>;
  ms: number;
  cached: boolean;
  ok: boolean;
}

const shared = new TtlCache<unknown>({ ttlMs: 60_000, max: 500 });

export interface KgClientOptions {
  hub: HubCall;
  project: string;
  login: string;
  cache?: TtlCache<unknown>;
  now?: () => number;
}

export function kgClient(opts: KgClientOptions) {
  const cache = opts.cache ?? shared;
  const now = opts.now ?? Date.now;
  const calls: KgCall[] = [];

  async function call<T>(tool: KgTool, args: Record<string, unknown>): Promise<T> {
    const started = now();
    const record = (cached: boolean, ok: boolean) => calls.push({ tool, args, ms: Math.max(0, now() - started), cached, ok });
    try {
      const { value, cached } = await cache.through(toolKey(opts.login, opts.project, tool, args), async () => {
        const res = await opts.hub(`/v1/kg/${encodeURIComponent(opts.project)}/tools/${tool}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ arguments: args }),
        });
        if (!res.ok) throw new HubError(res.status, `the hub refused ${tool} (${res.status})`);
        const out = (await res.json()) as { structuredContent?: unknown; content?: { type: string; text?: string }[]; isError?: boolean };
        if (out.isError) {
          const text = out.content?.find((c) => c.type === "text")?.text ?? "error";
          throw new KgToolError(tool, text.replace(/^error:\s*/, ""));
        }
        return out.structuredContent ?? {};
      });
      record(cached, true);
      return value as T;
    } catch (e) {
      record(false, false);
      throw e;
    }
  }

  return {
    calls,
    search: (query: string, limit = 12) =>
      call<{ results?: KgNode[]; truncated?: boolean }>("kg_search", { query, limit }).then((r) => r.results ?? []),
    context: (ids: string[], hops = 2, budgetTokens = 3000) =>
      call<{ nodes?: KgNode[]; edges?: KgEdge[]; seeds?: string[] }>("kg_context", { ids, hops, budget_tokens: budgetTokens }).then(
        (r) => ({ nodes: r.nodes ?? [], edges: r.edges ?? [], seeds: r.seeds ?? [] }),
      ),
    node: (id: string) => call<KgNodeAnswer>("kg_node", { id }),
  };
}

export type KgClient = ReturnType<typeof kgClient>;

/** Drop the cached answers of a project after a sync wrote to it, for every login. */
export function forgetProject(project: string, cache: TtlCache<unknown> = shared): void {
  cache.dropWhere((key) => key.split("\n")[1] === project);
}
