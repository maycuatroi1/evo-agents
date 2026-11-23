/** The hub's SSE paths a person may open through the BFF: a chat, or a run of a project. */
export function streamPath(kind: string, id: string, project: string | null): string | null {
  if (!/^\d{1,12}$/.test(id)) return null;
  if (kind === "chat") return `/v1/chats/${id}/stream`;
  if (kind === "run" && project && /^[a-z0-9][a-z0-9-]*$/.test(project)) {
    return `/v1/projects/${project}/runs/${id}/stream`;
  }
  return null;
}
