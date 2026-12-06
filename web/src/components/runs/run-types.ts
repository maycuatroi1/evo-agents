import type { components } from "@/lib/api/schema";

export type Schemas = components["schemas"];
export type Run = Schemas["Run"];
export type RunList = Schemas["RunList"];
export type RunState = Run["state"];
export type StateCounts = Schemas["StateCounts"];
export type ReadySteps = Schemas["ReadySteps"];
export type StepReadiness = Schemas["StepReadiness"];
export type DispatchRequest = Omit<Schemas["Dispatch"], "browser" | "identities"> & Partial<Pick<Schemas["Dispatch"], "browser" | "identities">>; // a browser sent only when asked for
export type PlanRunRequest = Omit<Schemas["PlanRunDispatch"], "session_per_step" | "browser" | "identities"> & { session_per_step?: true } & Partial<Pick<Schemas["PlanRunDispatch"], "browser" | "identities">>; // sent only when on

export type RunMode = DispatchRequest["mode"];
export type Approval = DispatchRequest["approval"];
export type RunKind = Run["kind"];
export type ActiveRun = Schemas["ActiveRun"];
export type PlanTimeout = PlanRunRequest["timeout_h"];

export type RunQuery = {
  states?: readonly RunState[];
  planId?: string | null;
  step?: string | null;
  workerId?: number | null;
  kind?: RunKind | null;
  account?: string | null;
  sessionRunId?: number | null; group?: "session" | null;
  q?: string;
  limit?: number;
  offset?: number;
};

export type RunEvent = Schemas["RunEvent"];
export type RunEventKind = RunEvent["kind"];
export type RunEventPage = Schemas["RunEvents"];
export type RunMessage = Schemas["Message"];
export type DiffLink = Schemas["DiffLink"];

export type RunLease = Schemas["RunLease"];

export type RunControl = "cancel" | "takeover" | "handback" | "approve" | "rerun";

export type AuthorRunRequest = Schemas["AuthorRunDispatch"];
export type AuthorTimeout = AuthorRunRequest["timeout_h"];
export type RunChat = Schemas["RunChat"];
export type ChatMessage = Schemas["ChatMessage"];
export type ChatStatus = RunChat["status"];
