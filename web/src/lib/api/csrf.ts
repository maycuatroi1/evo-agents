import { type ApiClient, call } from "./client";

export async function csrfHeaders(api: ApiClient): Promise<Record<string, string>> {
  const { csrf, header } = await call(api.GET("/v1/auth/web/csrf"));
  return { [header]: csrf };
}
