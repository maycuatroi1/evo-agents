import { useMutation, useQueryClient } from "@tanstack/react-query";

import { type ApiClient, call } from "@/lib/api/client";
import { browserApi } from "@/lib/api/browser";
import { csrfHeaders } from "@/lib/api/csrf";
import { isApiError } from "@/lib/api/errors";
import { LOGIN_PATH } from "@/lib/config";
import { planKeys } from "@/lib/plan-queries";

import { type Run, runKeys } from "./queries";

export async function buildCuratorPlan(api: ApiClient, project: string, planId: string): Promise<Run> {
  const headers = await csrfHeaders(api);
  return call(api.POST("/v1/projects/{project}/curator/plans/{plan_id}/build", { params: { path: { project, plan_id: planId } }, headers }));
}

export function useBuildCuratorPlan(project: string, planId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => buildCuratorPlan(browserApi(), project, planId),
    onError: (error) => {
      if (isApiError(error) && error.kind === "unauthorized") window.location.assign(LOGIN_PATH);
    },
    onSettled: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: runKeys.all(project) }),
        queryClient.invalidateQueries({ queryKey: planKeys.one(project, planId) }),
      ]),
  });
}
