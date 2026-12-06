import { queryOptions } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import type { ApiSource } from "@/lib/queries";

import { kgKeys } from "./queries";
import type { DecisionKind, KgDecision, KgNode, NewKgDecision } from "./types";

export const DECISION_KINDS: readonly DecisionKind[] = ["deprecate", "merge", "link"];
export const MAX_REASON = 1000;

export type DecisionStep = "accept" | "reject" | "undo";

export function decisionsAbout(decisions: readonly KgDecision[], ids: readonly string[]): KgDecision[] {
  const wanted = new Set(ids);
  return decisions.filter((d) => wanted.has(d.src) || (d.dst !== null && wanted.has(d.dst)));
}

export function decisionWhat(decision: Pick<KgDecision, "kind" | "src" | "rel" | "dst">): string {
  if (decision.kind === "merge") return `${decision.src} = ${decision.dst ?? ""}`;
  if (decision.rel !== null) return `${decision.src} -${decision.rel}-> ${decision.dst ?? ""}`;
  return decision.src;
}

export function decisionSteps(decision: Pick<KgDecision, "state">): DecisionStep[] {
  if (decision.state === "proposed") return ["accept", "reject"];
  if (decision.state === "active" || decision.state === "orphan") return ["undo"];
  return [];
}

export function decisionsToReview(decisions: readonly KgDecision[]): { proposed: KgDecision[]; orphans: KgDecision[] } {
  return {
    proposed: decisions.filter((d) => d.state === "proposed"),
    orphans: decisions.filter((d) => d.state === "orphan"),
  };
}

export function nodeDeprecation(node: Pick<KgNode, "props">): { reason: string; decision: number } | null {
  const found = node.props.deprecated;
  if (!found || typeof found !== "object") return null;
  const { reason, decision } = found as { reason?: unknown; decision?: unknown };
  return typeof reason === "string" && typeof decision === "number" ? { reason, decision } : null;
}

export const kgDecisionsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: kgKeys.decisions(project),
    queryFn: ({ signal }) => call(api().GET("/v1/kg/{project}/decisions", { params: { path: { project } }, signal })),
  });

export async function takeDecision(api: ApiClient, project: string, body: NewKgDecision) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/kg/{project}/decisions", { params: { path: { project } }, body, headers }));
}

export async function stepDecision(
  api: ApiClient,
  project: string,
  number: number,
  step: DecisionStep,
  body: { reason: string; base_rev: number },
) {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/kg/{project}/decisions/{number}/{step}", {
      params: { path: { project, number, step } },
      body,
      headers,
    }),
  );
}
