import { type ApiClient, call } from "@/lib/api/client";
import { csrfHeaders } from "@/lib/api/csrf";
import { isApiError } from "@/lib/api/errors";

export type PlanAction = "abandon" | "close";

export type PlanTarget = { plan_id: string; name: string; revision: number };

export type PlanFailure = { plan_id: string; name: string; status: number; message: string };

export type PlanWriteResult = { done: PlanTarget[]; failed: PlanFailure[] };

export async function writePlan(api: ApiClient, project: string, action: PlanAction, plan: PlanTarget, reason: string): Promise<void> {
  const headers = await csrfHeaders(api);
  const params = { path: { project, plan_id: plan.plan_id } };
  if (action === "abandon") {
    await call(
      api.POST("/v1/projects/{project}/plans/{plan_id}/abandon", { params, body: { reason, if_revision: plan.revision }, headers }),
    );
    return;
  }
  await call(api.POST("/v1/projects/{project}/plans/{plan_id}/complete", { params, body: { if_revision: plan.revision, mark_steps_done: false }, headers }));
}

export async function writeEach(
  plans: readonly PlanTarget[],
  write: (plan: PlanTarget) => Promise<void>,
): Promise<PlanWriteResult> {
  const result: PlanWriteResult = { done: [], failed: [] };
  for (const plan of plans) {
    try {
      await write(plan);
      result.done.push(plan);
    } catch (error) {
      const info = isApiError(error) ? error.info : { status: 0, message: String(error) };
      result.failed.push({ plan_id: plan.plan_id, name: plan.name, status: info.status, message: info.message });
    }
  }
  return result;
}
