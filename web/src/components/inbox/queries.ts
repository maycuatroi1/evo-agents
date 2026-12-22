import { keepPreviousData, queryOptions } from "@tanstack/react-query";
import type { Route } from "next";

import { decisionHref, runHref } from "@/components/runs/queries";
import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import { isApiError } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";
import type { ApiSource } from "@/lib/queries";
import type messages from "../../../messages/vi.json";

type Schemas = components["schemas"];
export type Notification = Schemas["Notification"];
export type NotificationList = Schemas["NotificationList"];
export type NotificationCount = Schemas["NotificationCount"];
export type NotificationKind = Notification["kind"];
export type NoticeKind = keyof (typeof messages)["inbox"]["noticeKind"];
export type Decision = Schemas["Decision"];
export type DecisionState = Decision["state"];
export type DecisionCategory = Decision["category"];
export type DecisionOption = Schemas["DecisionOption"];
export type AnswerRequest = Omit<Schemas["AnswerIn"], "as_rule"> & { as_rule?: boolean };

export const NOTIFICATION_KINDS = ["decision", "notice", "proposal"] as const satisfies readonly NotificationKind[];
export const INBOX_KINDS = [...NOTIFICATION_KINDS, "item"] as const;
export type InboxKind = (typeof INBOX_KINDS)[number];
export const NOTICE_KINDS = [
  "push_default_branch",
  "merge_default_branch",
  "plan_finished",
  "run_failed",
  "curator_brief",
  "curator_paused",
  "author_waiting",
  "chat_mention",
  "chat_added",
  "chat_mention_bridge",
  "plugin_disabled",
  "builder_proposal",
  "canvas_baseline",
  "merge_paused",
  "merge_held",
  "pm_daily",
  "pm_escalation",
  "run_outputs",
  "loop_paused",
  "goal_review",
  "loop_brief",
  "plugin_notice",
  "autonomy",
  "worker_doctor",
  "curator_probe_report",
  "opportunity_window",
  "market_install_request",
  "market_license_expiring",
  "kg_optimize",
  "kg_pipeline",
  "system_daily_cap",
  "srs_review",
  "srs_reviewed",
  "srs_comment",
  "ops_cap",
  "ops_paused",
  "ops_digest",
  "cron_paused",
  "cron_missed",
  "run_admin_action",
  "kg_build_halted",
  "network_unreached",
  "machine_stopped",
  "run_stuck",
  "plan_idle",
  "hub_behind",
  "agent_pool_empty",
  "srs_adopt",
  "rule_proposed",
  "channel_digest",
  "decide_item",
  "credential_expiry",
] as const satisfies readonly NoticeKind[];
export const DECISION_STATES = ["open", "answered", "expired", "cancelled"] as const satisfies readonly DecisionState[];
export const DECISION_CATEGORIES = [
  "deploy",
  "delete_data",
  "live_migration",
  "external_send",
  "spend_money",
  "architecture",
  "scope",
  "merge",
  "credential",
  "access",
] as const satisfies readonly DecisionCategory[];
export const HUB_DECISION_CATEGORIES = ["release", "loop", "autonomy"] as const satisfies readonly DecisionCategory[];

export const MAX_ANSWER_BYTES = 4 * 1024;
export const INBOX_REFRESH_MS = 10_000;
export const INBOX_PAGE = 50;
export const MAX_READ_IDS = 500;

export const INBOX_HREF = "/inbox" as Route;

export { decisionHref, runHref };

export type InboxQuery = {
  kind: InboxKind | null;
  project: string | null;
  unread: boolean;
  q: string;
  run: number | null;
  handler: InboxHandler | null;
  limit: number;
  offset: number;
};

export const INBOX_HANDLERS = ["ops", "person"] as const;
export type InboxHandler = (typeof INBOX_HANDLERS)[number];

export const inboxKeys = {
  all: ["me", "notifications"] as const,
  count: ["me", "notifications", "count"] as const,
  list: (query: InboxQuery) => ["me", "notifications", "list", query] as const,
  located: (id: number) => ["me", "decision-located", id] as const,
};

export function decisionKeys(project: string) {
  return {
    all: ["projects", project, "decisions"] as const,
    one: (id: number) => ["projects", project, "decisions", "one", id] as const,
  };
}

export const notificationCountQuery = (api: ApiSource) =>
  queryOptions({
    queryKey: inboxKeys.count,
    queryFn: ({ signal }) => call(api().GET("/v1/me/notifications/count", { signal })),
    refetchInterval: INBOX_REFRESH_MS,
  });

export const notificationsQuery = (api: ApiSource, query: InboxQuery) =>
  queryOptions({
    queryKey: inboxKeys.list(query),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/me/notifications", {
          params: {
            query: {
              ...(query.kind ? { kind: query.kind } : {}),
              ...(query.project ? { project: query.project } : {}),
              ...(query.unread ? { unread: true } : {}),
              ...(query.run !== null ? { run: query.run } : {}),
              ...(query.handler ? { handler: query.handler } : {}),
              ...(query.q ? { q: query.q } : {}),
              limit: query.limit,
              offset: query.offset,
            },
          },
          signal,
        }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval: INBOX_REFRESH_MS,
  });

export const decisionQuery = (api: ApiSource, project: string, id: number) =>
  queryOptions({
    queryKey: decisionKeys(project).one(id),
    queryFn: ({ signal }) =>
      call(
        api().GET("/v1/projects/{project}/decisions/{decision_id}", {
          params: { path: { project, decision_id: id } },
          signal,
        }),
      ),
    refetchInterval: (query) => {
      const decision = query.state.data;
      const moving = decision?.state === "open" || (decision?.state === "answered" && decision.delivered_at === null);
      return moving ? INBOX_REFRESH_MS : false;
    },
  });

export type LocatedDecision = { project: string; decision: Decision };

export const locateDecisionQuery = (api: ApiSource, id: number, projects: readonly string[]) =>
  queryOptions({
    queryKey: [...inboxKeys.located(id), [...projects].sort()] as const,
    queryFn: async ({ signal }): Promise<LocatedDecision | null> => {
      const answers = await Promise.allSettled(
        projects.map(async (project) => ({
          project,
          decision: await call(
            api().GET("/v1/projects/{project}/decisions/{decision_id}", {
              params: { path: { project, decision_id: id } },
              signal,
            }),
          ),
        })),
      );
      const found = answers.find((answer) => answer.status === "fulfilled");
      if (found && found.status === "fulfilled") return found.value;
      const failure = answers.find(
        (answer) => answer.status === "rejected" && !(isApiError(answer.reason) && (answer.reason.status === 404 || answer.reason.status === 403)),
      );
      if (failure && failure.status === "rejected") throw failure.reason;
      return null;
    },
    staleTime: Infinity, // a decision never moves to another project
  });

export async function markNotificationsRead(api: ApiClient, target: { ids: number[] } | { all: true }) {
  const headers = await csrfHeaders(api);
  const body = "all" in target ? { all: true } : { ids: target.ids, all: false };
  return call(api.POST("/v1/me/notifications/read", { body, headers }));
}

export async function markNotificationsUnread(api: ApiClient, ids: number[]) {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/me/notifications/unread", { body: { ids }, headers }));
}

export async function answerDecision(api: ApiClient, project: string, id: number, body: AnswerRequest): Promise<Decision> {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/projects/{project}/decisions/{decision_id}/answer", {
      params: { path: { project, decision_id: id } },
      body: body as Schemas["AnswerIn"], // as_rule is left out unless set: the hub reads it as false
      headers,
    }),
  );
}

export type ReverseRequest = Schemas["ReverseIn"];

export async function reverseDecision(api: ApiClient, project: string, id: number, body: ReverseRequest): Promise<Decision> {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/projects/{project}/decisions/{decision_id}/reverse", {
      params: { path: { project, decision_id: id } },
      body,
      headers,
    }),
  );
}

export type ForwardRequest = Schemas["ForwardIn"];
export type ForwardTarget = Schemas["ForwardTarget"];

export const forwardTargetsQuery = (api: ApiSource, project: string, id: number) =>
  queryOptions({
    queryKey: [...decisionKeys(project).one(id), "forward-targets"] as const,
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/decisions/{decision_id}/forward-targets", { params: { path: { project, decision_id: id } }, signal })),
  });

export async function forwardDecision(api: ApiClient, project: string, id: number, body: ForwardRequest): Promise<Decision> {
  const headers = await csrfHeaders(api);
  return call(
    api.POST("/v1/projects/{project}/decisions/{decision_id}/forward", {
      params: { path: { project, decision_id: id } },
      body,
      headers,
    }),
  );
}

export const answeredDecisionsQuery = (api: ApiSource, project: string) =>
  queryOptions({
    queryKey: [...decisionKeys(project).all, "answered"] as const,
    queryFn: ({ signal }) =>
      call(api().GET("/v1/projects/{project}/decisions", { params: { path: { project }, query: { state: ["answered"], limit: 50 } }, signal })),
    refetchInterval: INBOX_REFRESH_MS,
  });

export const HUB_VIAS = ["autopilot", "rule", "precedent", "orchestrator"] as const;
export type HubVia = (typeof HUB_VIAS)[number];

export function hubVia(decision: Pick<Decision, "answered_via">): HubVia | null {
  return HUB_VIAS.find((via) => via === decision.answered_via) ?? null;
}

export function hubAnswered(decision: Pick<Decision, "state" | "answered_via" | "reversed_at">): boolean {
  return decision.state === "answered" && hubVia(decision) !== null && !decision.reversed_at;
}
